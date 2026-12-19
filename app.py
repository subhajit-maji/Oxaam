#!/usr/bin/env python3

INVITE_URL       = "https://www.oxaam.com/invite/r/P4P3Y"
ALLOW_PROD       = True
USE_CURL_CFFI    = True
IMPERSONATE      = "chrome"

CONCURRENCY      = 1
TOTAL_SIGNUPS    = 99999999999
RAMP_SECONDS     = 0
REQUEST_TIMEOUT  = 20
SLEEP_MIN        = 1.5
SLEEP_MAX        = 2.0

EARLY_ABORT_N    = 50
EARLY_ABORT_RATE = 0.10

FIRST_NAMES  = ["Aarav","Vivaan","Aditya","Vihaan","Arjun","Sai","Reyansh","Ayaan",
                "Rohan","Rahul","Karan","Amit","Suresh","Deepak","Nikhil","Vikas",
                "Priya","Ananya","Diya","Isha","Kavya","Meera","Neha","Pooja",
                "Riya","Sneha","Tanvi","Anjali","Divya","Shreya","Nisha","Swati"]
LAST_NAMES   = ["Sharma","Verma","Patel","Kumar","Singh","Gupta","Reddy","Nair",
                "Joshi","Desai","Mehta","Shah","Agarwal","Mishra","Chauhan","Yadav",
                "Khan","Ansari","Kulkarni","Pawar","Jain","Bansal","Saxena","Tiwari"]
EMAIL_DOMAINS = ["example.test","test.example","mail.test","inbox.test"]

MAX_SAMPLE_ERRORS = 25
PRINT_PROGRESS    = True
# ═══════════════════════════════════════════════════════════════

import asyncio, json, random, re, string, sys, time
from dataclasses import dataclass, field
from statistics import mean
from typing import List
from urllib.parse import urlparse

if USE_CURL_CFFI:
    from curl_cffi.requests import AsyncSession as _CurlSession
    CLIENT = "curl_cffi"
else:
    import aiohttp
    CLIENT = "aiohttp"


# ─── extract human error message from re-rendered HTML ───
def extract_error(html: str) -> str:
    html = str(html)
    for pat in (
        r'<div[^>]*class="[^"]*(?:error|alert|notice|toast|flash|msg)[^"]*"[^>]*>(.*?)</div>',
        r'<p[^>]*class="[^"]*(?:error|alert|notice|flash|msg)[^"]*"[^>]*>(.*?)</p>',
        r'<span[^>]*class="[^"]*(?:error|alert|notice|flash|msg)[^"]*"[^>]*>(.*?)</span>',
        r'"error"\s*:\s*"([^"]+)"',
        r"'error'\s*:\s*'([^']+)'",
    ):
        m = re.search(pat, html, re.IGNORECASE | re.DOTALL)
        if m:
            t = re.sub(r'<[^>]+>', '', m.group(1))
            t = re.sub(r'\s+', ' ', t).strip()
            if 5 < len(t) < 300:
                return t
    for kw in ("already","invalid","wrong","wait","try again","too many",
               "blocked","captcha","verification","rate","limit","error"):
        m = re.search(r'[^<>]{5,200}' + kw + r'[^<>]{0,200}', html, re.IGNORECASE)
        if m:
            return m.group(0).strip()[:250]
    return "(no readable error)"


_counter = 0
_session_tag = str(int(time.time()))

def rand_email():
    global _counter
    _counter += 1
    f = random.choice(FIRST_NAMES).lower()
    l = random.choice(LAST_NAMES).lower()
    style = random.randint(1, 4)
    if style == 1:   local = f"{f}.{l}"
    elif style == 2: local = f"{f}_{l}{random.randint(1,999)}"
    elif style == 3: local = f"{f}{random.randint(10,9999)}"
    else:            local = f"{f}.{l}{random.randint(1,99)}"
    return f"{local}.{_session_tag}{_counter}@{random.choice(EMAIL_DOMAINS)}"

def rand_phone():
    return f"+91{random.choice('6789')}{random.randint(100000000, 999999999)}"

def rand_name():
    f, l = random.choice(FIRST_NAMES), random.choice(LAST_NAMES)
    if random.random() < 0.15:
        return f"{f} {random.choice(string.ascii_uppercase)}. {l}"
    return f"{f} {l}"

def rand_password():
    chars = string.ascii_letters + string.digits + "!@#$%&*"
    while True:
        p = "".join(random.choices(chars, k=random.randint(8, 14)))
        if (any(c.islower() for c in p) and any(c.isupper() for c in p)
                and any(c.isdigit() for c in p)):
            return p

def rand_fp():
    return "".join(random.choices("0123456789abcdef", k=32))

def is_safe_host(url):
    h = urlparse(url).hostname or ""
    return h in {"localhost","127.0.0.1"} or "staging" in h or "test" in h


@dataclass
class Stats:
    total: int = 0
    ok: int = 0
    fail: int = 0
    latencies_ms: List[float] = field(default_factory=list)
    statuses: dict = field(default_factory=dict)
    sample_errors: List[str] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def record(self, status, ms, err=None):
        async with self.lock:
            self.total += 1
            self.latencies_ms.append(ms)
            self.statuses[status] = self.statuses.get(status, 0) + 1
            if status in (302, 303):
                self.ok += 1
            else:
                self.fail += 1
                if err and len(self.sample_errors) < MAX_SAMPLE_ERRORS:
                    self.sample_errors.append(err)
            if PRINT_PROGRESS and self.total % 5 == 0:
                print(f"  ... {self.total}/{TOTAL_SIGNUPS}  ok={self.ok}  fail={self.fail}")

    def pct(self, p):
        if not self.latencies_ms:
            return 0.0
        s = sorted(self.latencies_ms)
        return s[min(len(s)-1, int(len(s)*p/100))]


# ─── one signup, given a session ───
async def signup_once(session, url):
    data = {
        "signup":   "1",
        "fp":       rand_fp(),
        "name":     rand_name(),
        "email":    rand_email(),
        "phone":    rand_phone(),
        "password": rand_password(),
        "website":  "",
    }
    t = time.perf_counter()
    try:
        if CLIENT == "curl_cffi":
            r = await session.post(url, data=data, allow_redirects=False,
                                   timeout=REQUEST_TIMEOUT, impersonate=IMPERSONATE)
            status = r.status_code
            txt = r.text
            body = txt() if callable(txt) else txt
            if asyncio.iscoroutine(body):
                body = await body
        else:
            async with session.post(url, data=data, allow_redirects=False,
                                    timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)) as r:
                status = r.status
                body = await r.text()
        ms = (time.perf_counter() - t) * 1000
        if status in (302, 303):
            return status, ms, None
        return status, ms, f"{status}: {extract_error(body)}"
    except Exception as e:
        return 0, (time.perf_counter() - t) * 1000, f"exc {type(e).__name__}: {e}"


# ─── FULL fresh signup: new session -> GET -> POST -> close ───
async def one_signup_fresh(url):
    if CLIENT == "curl_cffi":
        s = _CurlSession()
    else:
        s = aiohttp.ClientSession()
    try:
        # GET invite page to prime CF clearance + fresh session cookie
        try:
            if CLIENT == "curl_cffi":
                r = await s.get(url, timeout=REQUEST_TIMEOUT, impersonate=IMPERSONATE)
                txt = r.text
                b = txt() if callable(txt) else txt
                if asyncio.iscoroutine(b):
                    await b
            else:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)) as r:
                    await r.text()
        except Exception:
            pass

        # POST signup
        return await signup_once(s, url)
    finally:
        try:
            await s.close()
        except Exception:
            pass


# ─── worker: n fresh signups ───
async def worker(worker_id, url, n, stats, stop):
    for _ in range(n):
        if stop.is_set():
            return
        status, ms, err = await one_signup_fresh(url)
        await stats.record(status, ms, err)
        await asyncio.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))


async def main():
    if not is_safe_host(INVITE_URL) and not ALLOW_PROD:
        print("Refusing non-staging host.", file=sys.stderr)
        sys.exit(2)

    per, rem = divmod(TOTAL_SIGNUPS, CONCURRENCY)
    stats = Stats()
    stop = asyncio.Event()

    print(f"Client:   {CLIENT}" + (f" ({IMPERSONATE})" if CLIENT == "curl_cffi" else ""))
    print(f"Target:   {INVITE_URL}")
    print(f"Shape:    {CONCURRENCY} workers / {RAMP_SECONDS}s ramp / {TOTAL_SIGNUPS} total")
    print(f"Mode:     FRESH SESSION PER SIGNUP")
    print("-" * 60)

    tasks = []
    step = RAMP_SECONDS / max(CONCURRENCY, 1) if RAMP_SECONDS else 0
    for i in range(CONCURRENCY):
        n = per + (1 if i < rem else 0)
        tasks.append(asyncio.create_task(worker(i, INVITE_URL, n, stats, stop)))
        if step:
            await asyncio.sleep(step)
        if (stats.total >= EARLY_ABORT_N and stats.total > 0
                and stats.fail / stats.total > EARLY_ABORT_RATE):
            print(f"Early abort: failure > {EARLY_ABORT_RATE*100:.0f}%", file=sys.stderr)
            stop.set()
            break

    await asyncio.gather(*tasks, return_exceptions=True)

    err_rate = (stats.fail / stats.total * 100) if stats.total else 0
    print("\n=== RESULTS ===")
    print(f"total         {stats.total}")
    print(f"ok            {stats.ok}")
    print(f"fail          {stats.fail}")
    print(f"error_rate    {err_rate:.2f}")
    print(f"mean_ms       {round(mean(stats.latencies_ms),1) if stats.latencies_ms else 0}")
    print(f"p50_ms        {stats.pct(50):.1f}")
    print(f"p95_ms        {stats.pct(95):.1f}")
    print(f"p99_ms        {stats.pct(99):.1f}")
    print(f"statuses      {stats.statuses}")
    if stats.sample_errors:
        print("\nSample errors:")
        for e in stats.sample_errors:
            print("  -", e)


if __name__ == "__main__":
    asyncio.run(main())