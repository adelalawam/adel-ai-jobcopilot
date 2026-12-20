import os, re, json, sqlite3, hashlib, io
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
import streamlit as st

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv('JOB_COPILOT_DATA_DIR', APP_DIR / 'data'))
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR = DATA_DIR / 'uploads'
UPLOAD_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / 'jobcopilot.sqlite3'
HEADERS = {'User-Agent': 'Adel-AI-JobCopilot/1.0 (job discovery application)'}

st.set_page_config(page_title="Adel AI JobCopilot", page_icon="🎯", layout="wide")

# ---------------- Persistence ----------------
def connect():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with connect() as con:
        con.execute('''CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT, workplace TEXT,
            url TEXT, description TEXT, tags TEXT, source TEXT, posted_at TEXT,
            score REAL DEFAULT 0, score_reasons TEXT DEFAULT '', status TEXT DEFAULT 'Found',
            first_seen TEXT, last_seen TEXT)''')
        con.execute('''CREATE TABLE IF NOT EXISTS profile (
            key TEXT PRIMARY KEY, value TEXT NOT NULL)''')
        con.execute('''CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL UNIQUE,
            company TEXT, title TEXT, created_at TEXT, status TEXT, cover_letter TEXT,
            notes TEXT, FOREIGN KEY(job_id) REFERENCES jobs(id))''')

def set_profile(k, v):
    with connect() as con:
        con.execute('INSERT INTO profile(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (k, str(v)))

def get_profile(k, default=''):
    with connect() as con:
        r = con.execute('SELECT value FROM profile WHERE key=?', (k,)).fetchone()
    return r['value'] if r else default

def save_job(j):
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    with connect() as con:
        con.execute('''INSERT INTO jobs(id,title,company,location,workplace,url,description,tags,source,posted_at,score,score_reasons,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
        title=excluded.title, company=excluded.company, location=excluded.location, workplace=excluded.workplace,
        url=excluded.url, description=excluded.description, tags=excluded.tags, source=excluded.source,
        posted_at=excluded.posted_at, score=excluded.score, score_reasons=excluded.score_reasons,last_seen=excluded.last_seen''',
        (j['id'],j['title'],j['company'],j['location'],j['workplace'],j['url'],j['description'],j['tags'],j['source'],j['posted_at'],j['score'],j['score_reasons'],now,now))

def list_jobs():
    with connect() as con:
        return con.execute('SELECT * FROM jobs ORDER BY score DESC, last_seen DESC').fetchall()

def list_applications():
    with connect() as con:
        return con.execute('SELECT a.*,j.url,j.score,j.location FROM applications a JOIN jobs j ON j.id=a.job_id ORDER BY a.created_at DESC').fetchall()

def upsert_application(job, status, letter, notes=''):
    with connect() as con:
        con.execute('''INSERT INTO applications(job_id,company,title,created_at,status,cover_letter,notes)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET status=excluded.status,cover_letter=excluded.cover_letter,notes=excluded.notes''',
        (job['id'],job['company'],job['title'],datetime.now(timezone.utc).isoformat(timespec='minutes'),status,letter,notes))
        con.execute('UPDATE jobs SET status=? WHERE id=?', (status,job['id']))

# ---------------- CV extraction and matching ----------------
def extract_cv(upload):
    raw = upload.getvalue(); name = upload.name.lower()
    if name.endswith('.pdf'):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        return '\n'.join(p.extract_text() or '' for p in reader.pages)
    if name.endswith('.docx'):
        from docx import Document
        doc = Document(io.BytesIO(raw))
        chunks = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            chunks.extend(' | '.join(c.text for c in row.cells) for row in table.rows)
        return '\n'.join(chunks)
    if name.endswith('.txt'):
        return raw.decode('utf-8', errors='replace')
    raise ValueError('Upload a PDF, DOCX or TXT CV.')

def plain(s):
    s = re.sub(r'<[^>]+>', ' ', s or '')
    return re.sub(r'\s+', ' ', s).strip()

SKILL_TERMS = ['sql','python','power bi','tableau','excel','forecasting','workforce management','wfm','scheduling','capacity planning','data analysis','business intelligence','machine learning','statistics','reporting','dashboard','mysql','r','operations analytics','financial analysis','accounting','stakeholder management','optimization']

def score_job(cv, job, roles):
    cv_l = cv.lower(); desc = (job['title']+' '+job['description']+' '+job['tags']).lower()
    cv_terms = [x for x in SKILL_TERMS if x in cv_l]
    job_terms = [x for x in SKILL_TERMS if x in desc]
    matched = [x for x in job_terms if x in cv_l]
    role_hits = [r for r in roles if r.lower() in job['title'].lower()]
    # Transparent heuristic: skills 65%, role relevance 25%, experience/context terms 10%.
    skill_score = len(matched)/max(1,len(set(job_terms))) * 65 if job_terms else 0
    role_score = 25 if role_hits else (12 if any(w in job['title'].lower() for w in ['analyst','manager','scientist','planner','specialist']) else 0)
    context_terms = ['senior','lead','manager','operations','analytics','data','planning','reporting']
    context_score = min(10, sum(1 for t in context_terms if t in desc and t in cv_l) * 2)
    total = min(100, round(skill_score + role_score + context_score, 1))
    reasons = ', '.join(matched[:8]) if matched else 'No direct skill overlap detected'
    return total, reasons

# ---------------- Job sources ----------------
def germany_relevant(location, remote=False):
    loc = (location or '').lower()
    hints = ['germany','deutschland','berlin','munich','münchen','hamburg','frankfurt','cologne','köln','stuttgart','düsseldorf','leipzig','dresden','bremen','hannover','mainz','wiesbaden','rheinland-pfalz','bavaria','bayern','nrw','north rhine','baden-württemberg','saxony','essen','bonn','dortmund','lippstadt']
    return any(x in loc for x in hints) or ('remote' in loc and remote)

def fetch_arbeitnow(pages=3, keyword=''):
    results=[]
    for page in range(1, pages+1):
        r=requests.get('https://www.arbeitnow.com/api/job-board-api',params={'page':page},headers=HEADERS,timeout=25)
        r.raise_for_status(); payload=r.json()
        for x in payload.get('data',[]):
            title=plain(x.get('title')); company=plain(x.get('company_name')); loc=plain(x.get('location'))
            desc=plain(x.get('description')); tags=', '.join(x.get('tags') or []); remote=bool(x.get('remote'))
            if not germany_relevant(loc, remote): continue
            hay=f'{title} {company} {loc} {desc} {tags}'.lower()
            if keyword and keyword.lower() not in hay: continue
            raw_id=str(x.get('slug') or x.get('url') or title+company)
            jid='arbeitnow:'+hashlib.sha256(raw_id.encode()).hexdigest()[:24]
            results.append({'id':jid,'title':title,'company':company,'location':loc or ('Remote, Germany' if remote else 'Germany'),
                'workplace':'Remote' if remote else 'Not specified','url':x.get('url') or '', 'description':desc[:16000],
                'tags':tags,'source':'Arbeitnow','posted_at':str(x.get('created_at') or '')})
    return results

def fetch_greenhouse(board_token):
    token=board_token.strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]+',token): return []
    url=f'https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true'
    r=requests.get(url,headers=HEADERS,timeout=25); r.raise_for_status(); out=[]
    for x in r.json().get('jobs',[]):
        loc=plain((x.get('location') or {}).get('name',''))
        out.append({'id':f'greenhouse:{token}:{x.get("id")}','title':plain(x.get('title')),'company':token,
        'location':loc,'workplace':'Not specified','url':x.get('absolute_url') or '', 'description':plain(x.get('content'))[:16000],
        'tags':'','source':f'Greenhouse ({token})','posted_at':x.get('updated_at') or ''})
    return out

def fetch_lever(site):
    site=site.strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]+',site): return []
    r=requests.get(f'https://api.lever.co/v0/postings/{site}',params={'mode':'json'},headers=HEADERS,timeout=25); r.raise_for_status(); out=[]
    for x in r.json():
        cats=x.get('categories') or {}; loc=plain(cats.get('location') or '')
        desc=plain(x.get('descriptionPlain') or x.get('description') or '')
        out.append({'id':f'lever:{site}:{x.get("id")}','title':plain(x.get('text')),'company':site,'location':loc,
        'workplace':plain(cats.get('commitment') or 'Not specified'),'url':x.get('hostedUrl') or '', 'description':desc[:16000],
        'tags':plain(cats.get('team') or ''),'source':f'Lever ({site})','posted_at':''})
    return out

def make_letter(job, candidate, cv_text):
    relevant=[]
    cv=cv_text.lower()
    for term in SKILL_TERMS:
        if term in cv and (term in (job['description']+' '+job['title']+' '+job['tags']).lower()): relevant.append(term)
    skills=', '.join(relevant[:6]) or 'analytical and operational experience'
    return f'''Dear Hiring Team,\n\nI am writing to apply for the {job['title']} position at {job['company']}. My professional background includes experience in workforce management, operational planning, forecasting and performance analysis.\n\nThe role appears relevant to my experience, particularly in {skills}. I would welcome the opportunity to discuss how my background and skills could contribute to your team.\n\nThank you for considering my application.\n\nKind regards,\n{candidate or '[Your name]'}'''

init_db()
# ---------------- Styling ----------------
st.markdown('''<style>
.stApp{background:#071d22;color:#e8f4f2}.block-container{padding-top:2rem;max-width:1450px}
[data-testid="stSidebar"]{background:#06151a}.hero{padding:26px 28px;border:1px solid #17414a;border-radius:20px;background:linear-gradient(120deg,#0b2930,#103b3b)}
.hero h1{color:#e9fff8;margin:0}.hero p{color:#a8c9c4}.job{padding:16px;border:1px solid #20444a;border-radius:15px;background:#0b252b;margin:10px 0}
div[data-testid="stMetric"]{background:#0b252b;border:1px solid #20444a;padding:14px;border-radius:14px}
.stButton>button[kind="primary"]{background:#69d8b8;color:#05221d;border:0}
</style>''',unsafe_allow_html=True)

if 'cv_text' not in st.session_state: st.session_state.cv_text=get_profile('cv_text')
if 'roles' not in st.session_state:
    try: st.session_state.roles=json.loads(get_profile('roles',json.dumps(['Data Analyst','Senior Data Analyst','Data Scientist','Workforce Management Analyst','Workforce Management Manager','Business Intelligence Analyst','Operations Analyst','Planning Analyst','Forecasting Analyst','Reporting Analyst'])))
    except: st.session_state.roles=['Data Analyst','Data Scientist','Workforce Management Analyst','Operations Analyst']

with st.sidebar:
    st.markdown('## 🎯 Adel AI JobCopilot')
    st.caption('Your Germany-wide job search workspace')
    page=st.radio('Workspace',['Dashboard','Find jobs','My profile & CV','Applications','Integrations & settings'])
    st.divider(); st.caption('Candidate: Adel Alnadi')
    st.caption('Search threshold: 80% default')

if page=='Dashboard':
    st.markdown('<div class="hero"><h1>Adel AI JobCopilot</h1><p>Discover relevant vacancies. Evaluate fit. Prepare tailored applications. Track every opportunity.</p></div>',unsafe_allow_html=True)
    jobs=list_jobs(); apps=list_applications(); c1,c2,c3,c4=st.columns(4)
    c1.metric('Vacancies saved',len(jobs)); c2.metric('Applications tracked',len(apps)); c3.metric('80%+ matches',sum(1 for j in jobs if (j['score'] or 0)>=80)); c4.metric('CV loaded','Yes' if st.session_state.cv_text else 'No')
    st.subheader('Your workflow')
    st.write('1. Upload your CV.  2. Confirm target roles.  3. Search connected vacancy sources.  4. Review matches and prepare applications.  5. Submit on the employer website and record the result.')
    st.info('This release performs real vacancy discovery from configured public feeds and employer ATS boards. It does not silently submit applications, log into LinkedIn/Indeed/StepStone, bypass CAPTCHAs, or claim applications were sent. Use the employer application page to submit and then update the tracker.')
    st.subheader('Highest-ranked opportunities')
    for j in jobs[:8]: st.markdown(f"**{j['title']}** — {j['company']} · {j['location']} · **{j['score']:.0f}%** · {j['source']}")

elif page=='My profile & CV':
    st.header('Candidate profile')
    st.write('**Candidate name:** Adel Alnadi')
    upload=st.file_uploader('Upload your CV (PDF, DOCX or TXT)',type=['pdf','docx','txt'])
    if upload and st.button('Extract and save CV',type='primary'):
        try:
            text=extract_cv(upload)
            if len(text.strip())<80: st.error('Not enough text extracted. This may be a scanned PDF; upload a text-based PDF or DOCX.')
            else:
                st.session_state.cv_text=text; set_profile('cv_text',text); set_profile('cv_filename',upload.name); st.success(f'Saved CV: {upload.name}')
        except Exception as e: st.error(f'CV extraction failed: {e}')
    if st.session_state.cv_text:
        edited=st.text_area('Extracted CV text (edit if needed)',st.session_state.cv_text,height=300)
        if st.button('Save CV text'): st.session_state.cv_text=edited; set_profile('cv_text',edited); st.success('CV text saved.')
    roles_text=st.text_area('Target job titles (one per line)', '\n'.join(st.session_state.roles),height=190)
    if st.button('Save job preferences'):
        st.session_state.roles=[x.strip() for x in roles_text.splitlines() if x.strip()]; set_profile('roles',json.dumps(st.session_state.roles)); st.success('Job preferences saved.')
    st.caption('Suggested roles include data analytics, data science, WFM, BI, operations, planning, forecasting and reporting.')

elif page=='Find jobs':
    st.header('Discover opportunities')
    if not st.session_state.cv_text: st.warning('Upload your CV first to calculate a match score.')
    keyword=st.text_input('Optional keyword or skill',placeholder='e.g. SQL, Power BI, workforce planning')
    threshold=st.slider('Minimum match score',0,100,80,5)
    a,b=st.columns(2); pages=a.selectbox('Arbeitnow pages',range(1,11),index=2); include_remote=b.checkbox('Include Germany-based remote vacancies',True)
    greenhouse_tokens=[x.strip() for x in get_profile('greenhouse_boards','').splitlines() if x.strip()]
    lever_sites=[x.strip() for x in get_profile('lever_sites','').splitlines() if x.strip()]
    if st.button('Search connected sources',type='primary',disabled=not bool(st.session_state.cv_text)):
        found=[]; errors=[]
        with st.spinner('Searching live vacancy feeds...'):
            try: found.extend(fetch_arbeitnow(pages,keyword))
            except Exception as e: errors.append('Arbeitnow: '+str(e))
            for token in greenhouse_tokens:
                try: found.extend(fetch_greenhouse(token))
                except Exception as e: errors.append(f'Greenhouse {token}: {e}')
            for site in lever_sites:
                try: found.extend(fetch_lever(site))
                except Exception as e: errors.append(f'Lever {site}: {e}')
            unique={j['id']:j for j in found}; found=list(unique.values())
            if not include_remote: found=[j for j in found if j['workplace'].lower()!='remote']
            for j in found:
                j['score'],j['score_reasons']=score_job(st.session_state.cv_text,j,st.session_state.roles)
                save_job(j)
        st.success(f'Found and saved {len(found)} unique vacancies.')
        for err in errors: st.warning(err)
    jobs=[j for j in list_jobs() if (j['score'] or 0)>=threshold]
    st.caption(f'{len(jobs)} saved vacancies meet your {threshold}% threshold. Scores are heuristic indicators, not guarantees of qualification.')
    for j in jobs[:100]:
        with st.container(border=True):
            left,right=st.columns([5,1])
            with left:
                st.markdown(f"**{j['title']}**")
                st.write(f"{j['company']} · {j['location']} · {j['source']}")
                st.caption('Matched CV terms: '+(j['score_reasons'] or 'Not available'))
                st.write((j['description'] or '')[:500]+('…' if len(j['description'] or '')>500 else ''))
                if j['url']: st.link_button('Open original vacancy',j['url'])
            with right: st.metric('Match',f"{j['score']:.0f}%")

elif page=='Applications':
    st.header('Application workspace')
    jobs=list_jobs(); jobmap={f"{j['title']} — {j['company']} ({j['location']})":j for j in jobs}
    if not jobmap: st.info('Search for vacancies first.')
    else:
        selected=st.selectbox('Choose vacancy',list(jobmap.keys())); job=jobmap[selected]
        st.write(f"**Match:** {job['score']:.0f}%  ·  **Source:** {job['source']}")
        if job['url']: st.link_button('Open employer application page',job['url'])
        if not st.session_state.cv_text: st.warning('Upload your CV to prepare an application.')
        candidate=st.text_input('Candidate name',get_profile('candidate_name','Adel Alnadi'))
        if st.button('Save candidate name'): set_profile('candidate_name',candidate)
        draft=make_letter(job,candidate,st.session_state.cv_text)
        letter=st.text_area('Tailored cover-letter draft (review and edit)',draft,height=300)
        st.warning('Review every statement, CV attachment, eligibility answer and employer-specific question yourself. This app has not submitted the application.')
        status=st.selectbox('Application status',['Prepared','Ready for review','Applied manually','Interview','Rejected','No response','Withdrawn'])
        notes=st.text_area('Notes')
        if st.button('Save application tracker record',type='primary'):
            upsert_application(job,status,letter,notes); st.success('Application record saved. Duplicate records for this vacancy are prevented.')
    st.divider(); st.subheader('Tracked applications')
    for a in list_applications(): st.write(f"**{a['title']}** — {a['company']} · {a['status']} · {a['created_at'][:10]}")

elif page=='Integrations & settings':
    st.header('Integrations and settings')
    st.write('**Active public source:** Arbeitnow job-board API.')
    st.markdown('### Employer career-board integrations')
    st.caption('Add public Greenhouse board tokens or Lever site names for employers you want to monitor. These are public vacancy feeds, not candidate application permissions.')
    gh=st.text_area('Greenhouse board tokens (one per line)',get_profile('greenhouse_boards',''),placeholder='companyname')
    lv=st.text_area('Lever site names (one per line)',get_profile('lever_sites',''),placeholder='companyname')
    if st.button('Save integrations'): set_profile('greenhouse_boards',gh); set_profile('lever_sites',lv); st.success('Integration settings saved.')
    st.markdown('### Data and privacy')
    st.write(f'Local database: `{DB_PATH}`')
    st.write('Your CV and application records are stored in the local data folder. Do not commit the data folder or secrets to GitHub.')
    st.markdown('### Current limitations')
    st.warning('LinkedIn, Indeed and StepStone do not provide unrestricted candidate-side APIs for general search and automatic application. This app does not scrape behind logins, bypass platform controls, or submit forms without an authorized integration. Daily background search requires deploying the app and configuring an external scheduler; opening the Streamlit page alone does not run a background service.')
    apps=list_applications()
    if apps:
        import pandas as pd
        csv=pd.DataFrame([dict(a) for a in apps]).to_csv(index=False).encode('utf-8-sig')
        st.download_button('Export application tracker (CSV)',csv,'adel_job_applications.csv','text/csv')
