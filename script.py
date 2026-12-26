#!/usr/bin/env python3
import os, sys, json, re, time, base64, urllib.request, urllib.error
from playwright.sync_api import sync_playwright

JOB = os.environ.get('JOB', 'bitpay')
TOKEN = os.environ.get('GITHUB_TOKEN', '')
REPO = os.environ.get('GITHUB_REPOSITORY', '')
BRANCH = 'main'
DIRP = 'out/%s' % JOB
LOCAL = 'shots/%s' % JOB
os.makedirs(LOCAL, exist_ok=True)
LOG = []
SEQ = [0]

START = {
    'bitpay': 'https://bitpay.com/authenticate/signup',
    'namesilo': 'https://www.namesilo.com/sign-up',
    'regery': 'https://regery.com/signup?returnUrl=/cart/preview',
}

def log(ev, **kw):
    kw['ev'] = ev; kw['t'] = time.strftime('%H:%M:%S', time.gmtime())
    LOG.append(kw)
    if len(LOG) > 300: del LOG[:100]
    print(json.dumps(kw, ensure_ascii=False)[:1500], flush=True)

def gh(method, path, body=None, timeout=30):
    url = 'https://api.github.com' + path
    hdr = {'Authorization': 'token ' + TOKEN, 'User-Agent': 'gh-actions', 'Accept': 'application/vnd.github+json'}
    data = None
    if body is not None:
        data = json.dumps(body).encode(); hdr['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=timeout); b = r.read()
        try: return r.status, json.loads(b)
        except Exception: return r.status, b
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')[:300]
    except Exception as e:
        return 0, str(e)[:200]

def gh_put(path, data, msg=None):
    if isinstance(data, str): data = data.encode()
    s, d = gh('GET', '/repos/%s/contents/%s?ref=%s&cb=%d' % (REPO, path, BRANCH, int(time.time()*1000)))
    sha = d.get('sha') if isinstance(d, dict) else None
    body = {'message': msg or ('update ' + path), 'content': base64.b64encode(data).decode(), 'branch': BRANCH}
    if sha: body['sha'] = sha
    s, d = gh('PUT', '/repos/%s/contents/%s' % (REPO, path), body)
    if s not in (200, 201): log('gh_put_err', path=path, s=s, d=str(d)[:200])
    return s

def gh_cmd():
    # API first (authoritative); raw fallback
    s, d = gh('GET', '/repos/%s/contents/%s/cmd.json?ref=%s&cb=%d' % (REPO, DIRP, BRANCH, int(time.time()*1000)), timeout=15)
    if isinstance(d, dict) and d.get('content'):
        try: return json.loads(base64.b64decode(d['content']).decode())
        except Exception: pass
    url = 'https://raw.githubusercontent.com/%s/%s/%s/cmd.json?t=%d' % (REPO, BRANCH, DIRP, int(time.time()*1000))
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'gh-actions', 'Cache-Control': 'no-cache'})
        r = urllib.request.urlopen(req, timeout=15)
        return json.loads(r.read().decode())
    except Exception:
        return None

def frame_by(page, sub):
    for f in page.frames:
        if f != page.main_frame and sub in (f.url or ''):
            return f
    return None

def do_cmds(page, cmds):
    res = []
    for c in cmds:
        op = c[0] if c else '?'
        try:
            if op == 'goto':
                page.goto(c[1], wait_until='domcontentloaded', timeout=60000); res.append(('goto', c[1][:100]))
            elif op == 'click':
                page.mouse.click(c[1], c[2]); res.append(('click', c[1], c[2]))
            elif op == 'click_sel':
                page.click(c[1], timeout=8000); res.append(('click_sel', c[1]))
            elif op == 'fill':
                page.fill(c[1], c[2], timeout=8000); res.append(('fill', c[1]))
            elif op == 'type':
                page.keyboard.type(c[1]); res.append(('type', len(c[1])))
            elif op == 'key':
                page.keyboard.press(c[1]); res.append(('key', c[1]))
            elif op == 'sleep':
                time.sleep(min(float(c[1]), 60)); res.append(('sleep', c[1]))
            elif op == 'wait_sel':
                page.wait_for_selector(c[1], timeout=int(c[2]) * 1000 if len(c) > 2 else 15000); res.append(('wait_sel', c[1]))
            elif op == 'eval':
                v = page.evaluate(c[1]); res.append(('eval', str(v)[:1500]))
            elif op == 'fclick':
                f = frame_by(page, c[1]); f.click(c[2], timeout=8000) if f else None; res.append(('fclick', c[1], c[2], bool(f)))
            elif op == 'feval':
                f = frame_by(page, c[1]); v = f.evaluate(c[2]) if f else 'NOFRAME'; res.append(('feval', str(v)[:1500]))
            elif op == 'fkey':
                f = frame_by(page, c[1]); f.press(c[2]) if f else None; res.append(('fkey', c[1], c[2], bool(f)))
            elif op == 'ftiles':
                f = frame_by(page, c[1])
                v = f.evaluate("""(idx) => {
                    const tds=[...document.querySelectorAll('td')].filter(td=>td.getBoundingClientRect().width>30 && td.querySelector('img, canvas, [role=img], div[style*="background"]'));
                    const r=[]; for (const i of idx){ const td=tds[i]; if(td){ td.click(); r.push(i);} }
                    return 'tiles_total='+tds.length+' clicked='+JSON.stringify(r);
                }""", c[2]) if f else 'NOFRAME'
                res.append(('ftiles', v))
            elif op == 'shot':
                name = c[1] if len(c) > 1 else None
                if name:
                    try:
                        page.screenshot(path=LOCAL + '/' + name, type='jpeg', quality=70)
                        gh_put(DIRP + '/' + name, open(LOCAL + '/' + name, 'rb').read())
                    except Exception as e:
                        res.append(('shot_err', str(e)[:100]))
                res.append(('shot', name))
            elif op == 'next':
                res.append(('next',)); return res
            elif op == 'quit':
                res.append(('quit',)); return res
            else:
                res.append(('unknown', op))
        except Exception as e:
            res.append((op, 'ERR ' + str(e)[:200]))
        time.sleep(0.3)
    return res

def capture(page, tag):
    try:
        st = page.evaluate("""() => ({
          url: location.href, title: document.title,
          text: (document.body.innerText||'').slice(0,4500),
          inputs: [...document.querySelectorAll('input,textarea,select,button')].filter(e=>e.getClientRects().length).slice(0,80).map(e=>({tag:e.tagName, type:e.type||'', name:e.name||'', id:e.id||'', ph:e.placeholder||'', txt:(e.innerText||e.value||'').trim().slice(0,50), r:(()=>{const b=e.getBoundingClientRect(); return [Math.round(b.x),Math.round(b.y),Math.round(b.width),Math.round(b.height)];})()})),
          iframes: [...document.querySelectorAll('iframe')].filter(e=>e.getClientRects().length).slice(0,20).map(e=>({src:(e.src||'').slice(0,140), r:(()=>{const b=e.getBoundingClientRect(); return [Math.round(b.x),Math.round(b.y),Math.round(b.width),Math.round(b.height)];})()})),
          links: [...document.querySelectorAll('a[href]')].slice(0,60).map(a=>({t:(a.innerText||'').trim().slice(0,60), h:a.getAttribute('href')}))
        })""")
    except Exception as e:
        st = {'err': str(e)[:200]}
    st['tag'] = tag; st['frames_all'] = [(f.url or '')[:120] for f in page.frames]
    st['log'] = LOG[-20:]
    st['seq'] = int(SEQ[0])
    return st

def shot_save(page):
    name = 'shot_%03d.jpg' % SEQ[0]
    p = LOCAL + '/' + name
    try: page.screenshot(path=p, type='jpeg', quality=70)
    except Exception: pass
    try: gh_put(DIRP + '/' + name, open(p, 'rb').read())
    except Exception: pass
    return name

def push_state(page, tag, extra=None):
    sname = shot_save(page)
    st = capture(page, tag); st['shot'] = sname
    if extra: st.update(extra)
    gh_put(DIRP + '/state.json', json.dumps(st, ensure_ascii=False, indent=1)[:250000])
    return st

def pause(page, tag, maxwait=1500):
    SEQ[0] += 1
    push_state(page, tag)
    log('pause_begin', tag=tag, seq=SEQ[0]); print('PAUSED', flush=True)
    last_seq = 0; t0 = time.time()
    while time.time() - t0 < maxwait:
        cmd = gh_cmd()
        if isinstance(cmd, dict) and int(cmd.get('seq', 0)) > last_seq:
            last_seq = int(cmd['seq'])
            res = do_cmds(page, cmd.get('cmds') or [])
            log('cmds', seq=last_seq, res=str(res)[:1000])
            SEQ[0] += 1
            push_state(page, tag, {'cmd_seq': last_seq, 'last_cmds': str(res)[:1500]})
            if any(r and r[0] == 'quit' for r in res):
                raise SystemExit(0)
            if any(r and r[0] == 'next' for r in res):
                return
        time.sleep(2)
    log('pause_timeout', tag=tag)

def attach(page):
    def on_resp(r):
        try:
            u = r.url
            if r.request.resource_type in ('xhr', 'fetch') and not re.search(r'\.(png|jpg|jpeg|webp|svg|woff2?|css|ico|js)(\?|$)', u):
                b = ''
                try: b = r.text()[:600]
                except Exception: pass
                log('net', m=r.request.method, s=r.status, u=u[-160:], post=(r.request.post_data or '')[:300], body=b[:500])
        except Exception: pass
    page.on('response', on_resp)

def main():
    log('start', job=JOB, repo=REPO)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=['--no-sandbox', '--disable-blink-features=AutomationControlled', '--disable-dev-shm-usage'])
        ctx = browser.new_context(viewport={'width': 1366, 'height': 900}, locale='en-US', timezone_id='America/New_York')
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        page = ctx.new_page()
        attach(page)
        try:
            page.goto(START.get(JOB, START.get(JOB.split('-')[0], 'https://example.com')), wait_until='domcontentloaded', timeout=60000)
        except Exception as e:
            log('goto_err', err=str(e)[:200])
        time.sleep(6)
        for attempt in range(2):
            try: tt = page.title()
            except Exception: tt = ''
            if 'Attention Required' in (tt or ''):
                log('waf_block_retry', attempt=attempt, title=tt)
                time.sleep(2)
                try: page.goto(START.get(JOB, START.get(JOB.split('-')[0], 'https://example.com')), wait_until='domcontentloaded', timeout=60000)
                except Exception as e: log('goto_err2', err=str(e)[:150])
                time.sleep(6)
            else:
                break
        pause(page, 'start')
        log('done', job=JOB)
        browser.close()

if __name__ == '__main__':
    main()
