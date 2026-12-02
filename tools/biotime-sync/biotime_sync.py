#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
مزامنة BioTime -> برنامج المتابعة (قسم الموارد البشرية)
- يسحب الموظفين وحركات البصمة الجديدة من BioTime (API محلي)
- يرفعها إلى حسابك على Firebase (مجموعة maham_files) ليدمجها البرنامج تلقائيًا
لا يحتاج أي مكتبات خارجية (Python 3.8+).
تشغيل:  python biotime_sync.py          (مزامنة جديدة فقط)
        python biotime_sync.py --full   (إعادة سحب كل الحركات)
"""
import base64, json, math, os, sys, time, urllib.error, urllib.parse, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, 'config.json')
STATE_PATH = os.path.join(BASE, 'state.json')
LOG_PATH = os.path.join(BASE, 'sync.log')
CHUNK = 700000


def log(msg):
    line = time.strftime('%Y-%m-%d %H:%M:%S') + '  ' + str(msg)
    print(line)
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 200000:
            os.replace(LOG_PATH, LOG_PATH + '.old')
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


def http(method, url, headers=None, body=None, timeout=60):
    data = None
    h = {'Accept': 'application/json'}
    h.update(headers or {})
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode('utf-8', 'replace')
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {'raw': raw[:300]}


# ---------------------------------------------------------------- BioTime
class BioTime:
    def __init__(self, cfg):
        self.base = cfg['biotime_url'].rstrip('/')
        self.user, self.pw = cfg['biotime_user'], cfg['biotime_password']
        self.auth = {}

    def login(self):
        why = []
        for path, scheme in [('/jwt-api-token-auth/', 'JWT'), ('/api-token-auth/', 'Token'), ('/staff-api-token-auth/', 'Token')]:
            st, j = http('POST', self.base + path, body={'username': self.user, 'password': self.pw})
            tok = (j.get('token') or j.get('access')) if isinstance(j, dict) else None
            if st == 200 and tok:
                for sch in ([scheme, 'Bearer'] if scheme == 'JWT' else [scheme]):
                    self.auth = {'Authorization': '%s %s' % (sch, tok)}
                    if self.ping():
                        return sch
                why.append('%s: دخول ناجح لكن رفض التوكن' % path)
            else:
                why.append('%s: %s %s' % (path, st, (j.get('detail') if isinstance(j, dict) else '') or ''))
        basic = base64.b64encode(('%s:%s' % (self.user, self.pw)).encode('utf-8')).decode()
        self.auth = {'Authorization': 'Basic ' + basic}
        if self.ping():
            return 'Basic'
        why.append('Basic: مرفوض')
        raise RuntimeError('تعذر تسجيل الدخول إلى BioTime — تحقق من biotime_user وbiotime_password | ' + ' | '.join(why))

    def ping(self):
        st, _ = http('GET', self.base + '/personnel/api/areas/?page_size=1', self.auth)
        return st == 200

    def pages(self, path):
        url = self.base + path
        out = []
        while url:
            st, j = http('GET', url, self.auth)
            if st != 200:
                raise RuntimeError('فشل الطلب %s (%s)' % (path, st))
            out.extend(j.get('data', []))
            nxt = j.get('next')
            url = (self.base + urllib.parse.urlparse(nxt).path + '?' + urllib.parse.urlparse(nxt).query) if nxt else None
        return out

    def employees(self):
        return self.pages('/personnel/api/employees/?page_size=500')

    def transactions(self, last_id):
        return self.pages('/iclock/api/transactions/?page_size=1000&last_id=%d' % last_id)


def nm(x, *keys):
    if isinstance(x, dict):
        for k in keys:
            if x.get(k):
                return str(x[k])
        return ''
    return '' if x is None else str(x)


def slim_emp(e):
    name = (e.get('full_name') or ' '.join(filter(None, [e.get('first_name'), e.get('last_name')]))).strip()
    return {'code': str(e.get('emp_code', '')).strip(), 'name': name,
            'dept': nm(e.get('department'), 'dept_name'), 'position': nm(e.get('position'), 'position_name'),
            'hire': e.get('hire_date') or '', 'phone': e.get('mobile') or e.get('contact_tel') or '',
            'email': e.get('email') or ''}


# ---------------------------------------------------------------- Firebase
class Firebase:
    def __init__(self, cfg):
        self.key, self.pid = cfg['firebase_api_key'], cfg['firebase_project']
        self.email, self.pw = cfg['firebase_email'], cfg['firebase_password']
        self.ident = cfg.get('identity_url', 'https://identitytoolkit.googleapis.com').rstrip('/')
        self.fs = cfg.get('firestore_url', 'https://firestore.googleapis.com').rstrip('/')
        self.tok = {}
        self.uid = ''

    def login(self):
        st, j = http('POST', '%s/v1/accounts:signInWithPassword?key=%s' % (self.ident, urllib.parse.quote(self.key)),
                     body={'email': self.email, 'password': self.pw, 'returnSecureToken': True})
        if st != 200 or 'idToken' not in j:
            raise RuntimeError('تعذر تسجيل الدخول إلى Firebase (%s) — تحقق من البريد وكلمة المرور ومفتاح API' % (j.get('error', {}).get('message', st) if isinstance(j, dict) else st))
        self.tok = {'Authorization': 'Bearer ' + j['idToken']}
        self.uid = j['localId']

    def doc(self, key, i):
        return '%s/v1/projects/%s/databases/(default)/documents/maham_files/%s_%s_%d' % (self.fs, self.pid, self.uid, key, i)

    def get(self, key):
        st, j = http('GET', self.doc(key, 0), self.tok)
        if st == 404:
            return None
        if st != 200:
            raise RuntimeError('تعذر قراءة المستند (%s)' % st)
        f = j['fields']
        n = int(f['n']['integerValue'])
        s = f['d']['stringValue']
        for i in range(1, n):
            st, j = http('GET', self.doc(key, i), self.tok)
            if st != 200:
                raise RuntimeError('مستند ناقص (جزء %d)' % i)
            s += j['fields']['d']['stringValue']
        return json.loads(s)

    def put(self, key, obj):
        s = json.dumps(obj, ensure_ascii=True, separators=(',', ':'))
        n = max(1, math.ceil(len(s) / CHUNK))
        for i in range(n):
            body = {'fields': {'uid': {'stringValue': self.uid}, 'id': {'stringValue': key},
                               'i': {'integerValue': str(i)}, 'n': {'integerValue': str(n)},
                               'd': {'stringValue': s[i * CHUNK:(i + 1) * CHUNK]},
                               't': {'integerValue': str(int(time.time() * 1000))}}}
            st, j = http('PATCH', self.doc(key, i), self.tok, body)
            if st != 200:
                msg = j.get('error', {}).get('message', '') if isinstance(j, dict) else ''
                raise RuntimeError('تعذر الرفع (%s) %s — تأكد أن قاعدة maham_files منشورة في Firestore' % (st, msg))


# ---------------------------------------------------------------- main
def load_json(path, default):
    try:
        with open(path, encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def merge(doc, emps, txs):
    punches = doc.setdefault('punches', {})
    added, mx = 0, 0
    for t in txs:
        mx = max(mx, int(t.get('id') or 0))
        code = str(t.get('emp_code', '')).strip()
        pt = str(t.get('punch_time', ''))
        if not code or len(pt) < 16:
            continue
        day, tm = pt[:10], pt[11:16]
        arr = punches.setdefault(code, {}).setdefault(day, [])
        if tm not in arr:
            arr.append(tm)
            arr.sort()
            added += 1
    doc['emps'] = [e for e in emps if e['code']]
    doc['t'] = int(time.time() * 1000)
    return added, mx


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:  # noqa
        pass
    cfg = load_json(CFG_PATH, None)
    if isinstance(cfg, dict):
        cfg = {k: (v.strip() if isinstance(v, str) else v) for k, v in cfg.items()}
    if not cfg:
        log('لا يوجد config.json — انسخه من البرنامج (الموارد البشرية ← الإعدادات ← مزامنة تلقائية)')
        return 2
    need = ['biotime_url', 'biotime_user', 'biotime_password', 'firebase_api_key', 'firebase_project', 'firebase_email', 'firebase_password', 'company_id']
    miss = [k for k in need if not str(cfg.get(k, '')).strip()]
    if miss:
        log('حقول ناقصة في config.json: ' + ', '.join(miss))
        return 2
    state = load_json(STATE_PATH, {'last_id': 0})
    full = '--full' in sys.argv
    last_id = 0 if full else int(state.get('last_id', 0))
    try:
        bt = BioTime(cfg)
        scheme = bt.login()
        emps = [slim_emp(e) for e in bt.employees()]
        fb = Firebase(cfg)
        fb.login()
        key = 'hrpunch_' + cfg['company_id']
        doc = None if full else fb.get(key)
        if doc is None:
            doc, last_id = {}, 0  # لا نسخة سحابية: سحب كامل
        txs = bt.transactions(last_id)
        added, mx = merge(doc, emps, txs)
        fb.put(key, doc)
        state['last_id'] = max(last_id, mx)
        with open(STATE_PATH, 'w', encoding='utf-8') as f:
            json.dump(state, f)
        log('تمت المزامنة (%s): حركات جديدة %d من %d، موظفون %d، آخر معرّف %d' % (scheme, added, len(txs), len(emps), state['last_id']))
        return 0
    except Exception as e:  # noqa
        log('خطأ: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
