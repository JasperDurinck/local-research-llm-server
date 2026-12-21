"""Signing in: name + password, API key, or single sign-on (OpenID Connect). The browser gets a session cookie that
page scripts cannot read; programs send an API key."""
import asyncio, base64, hashlib, hmac, re, secrets, time
from urllib.parse import urlencode

import httpx
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

import accounts as A
import app as G
import config as C

SESSION_DAYS = 30
failures = {}                     # (account name, address) -> times of recent sign-ins that did not succeed
checking = asyncio.Semaphore(2)   # checking a password is slow on purpose
_seal = secrets.token_bytes(32)   # for the cookie of a single sign-on that is under way
used = {}                         # sign-ons that came back: each works once
_provider = {}                    # issuer -> (time, its configuration)


def cookie():
    return f"llm_session_{G._config().get('GATEWAY_PORT', '8080')}"


def _https(request):
    return request.url.scheme == "https" or A.settings()["sso"].get("public_url", "").startswith("https://")


def session_response(request, name, body=None, redirect=None):
    r = RedirectResponse(redirect, status_code=303) if redirect else JSONResponse(body)
    r.set_cookie(cookie(), A.session_create(name, SESSION_DAYS), max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                 secure=_https(request), path="/")
    return r


def from_cookie(request):
    """The account of the session cookie. Changes also need our own header, which other sites cannot send (CSRF)."""
    c = request.cookies.get(cookie())
    if not c or (request.method not in ("GET", "HEAD") and request.headers.get("x-llm-web") != "1"):
        return None
    return A.session_lookup(c)


async def _password(name, pw):
    row = A.password_row(name)                # the database only from this thread; the slow part in another one
    return await asyncio.to_thread(A.password_match, row, pw)


def _foreign_form(request):
    """A form on another site can send these types without asking, and would sign someone in to an account of its maker, or out."""
    return "origin" in request.headers and request.headers.get("content-type", "").split(";")[0].strip().lower() in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data")


async def login(request):
    """POST /v1/login {"name", "password"} or {"key"}: start a browser session."""
    if _foreign_form(request):
        return G._err(403, "send JSON", "forbidden")
    j = await G._json(request)
    j = j if isinstance(j, dict) else {}
    if j.get("key"):
        key = str(j["key"])
        acc = {"name": "admin", "role": "admin"} if G.is_master(key) else A.lookup(key)
        if acc and acc.get("only_agent"):
            return G._err(403, "this key is for a program that talks to one agent; it cannot sign in", "forbidden")
        return session_response(request, acc["name"], {"name": acc["name"], "role": acc["role"]}) if acc else G._err(401, "unknown key", "auth")
    name, pw = str(j.get("name", "")).strip().lower(), str(j.get("password", ""))
    now, at = time.time(), (name, request.client.host if request.client else "")
    for k in [k for k, l in failures.items() if l[-1] < now - 300]:
        del failures[k]
    here = [t for t in failures.get(at, []) if t > now - 300]
    if len(here) >= 5 or sum(t > now - 300 for k, l in failures.items() if k[0] == name for t in l) >= 50 or len(failures) >= 10000:      # from this address; from all together
        return G._err(429, "too many failed attempts; wait 5 minutes", "rate_limit")
    failures[at] = here + [now]               # counts from the start, so that many at the same time do not slip through
    async with checking:
        good = await _password(name, pw)
    if good and A.is_pending(name):
        return G._err(403, "your account is waiting for an admin to approve it", "pending")
    if not good:
        return G._err(401, "wrong name or password", "auth")
    failures.pop(at, None)
    acc = A.account(name)
    return session_response(request, name, acc)


async def logout(request):
    if _foreign_form(request):
        return G._err(403, "send JSON", "forbidden")
    A.session_delete(request.cookies.get(cookie(), ""))
    r = JSONResponse({"signed_out": True})
    r.delete_cookie(cookie(), path="/")
    return r


async def register(request):
    """POST /v1/register {"name", "token", "password"?, "email"?, "note"?}. token: the registration token, or the master
    key to create an admin. Returns an API key once. The password is for the web page."""
    j = await G._json(request)
    j = j if isinstance(j, dict) else {}
    tok = str(j.get("token", ""))
    admin, s = G.is_master(tok), A.settings()
    tier = None if admin else A.invite_tier(tok)
    if tier is not None and tier not in s["tiers"]:
        tier = s["default_tier"]
    if not admin and tier is None and s["registration"] == "closed":
        return G._err(403, "registration is closed; ask the admin for an invite", "forbidden")
    if not admin and tier is None and not secrets.compare_digest(tok.encode(), A.registration_token().encode()):
        return G._err(403, "wrong registration token (see ~/.config/local-llm/register_token on the server, or ask the admin)", "forbidden")
    try:
        key = A.create(str(j.get("name", "")), "admin" if admin else "user", j.get("note"), password=j.get("password"), email=j.get("email"), tier=tier,
                       pending=not admin and tier is None and s["registration"] == "approve")
    except ValueError as e:
        return G._err(409 if "exists" in str(e) else 400, str(e), "bad_request")
    if admin:
        G.AL.add("master key", f"made admin account {j['name']}")
    if tier is not None:
        A.invite_use(tok)
    if A.is_pending(j["name"]):
        return JSONResponse({"name": j["name"], "role": "user", "key": key, "pending": True,
                             "note": "store the key now: it is shown only once. It works as soon as an admin has approved the account"}, status_code=202)
    acc = A.account(j["name"])
    return JSONResponse({"name": j["name"], "role": acc["role"], "key": key, "models": G._allowed(acc),
                         "note": "store the key now: it is shown only once"})


async def password(request):
    """POST /v1/me/password {"new", "old"}: old is needed when a password is set. Ends all other sessions."""
    if not G._authorized(request):
        return G._err(401, "sign in first", "auth")
    name, j = request.state.acc["name"], await G._json(request) or {}
    if name == "admin":
        return G._err(400, "this is the built-in admin (master key); create your own admin account first", "bad_request")
    if A.has_password(name) and not await _password(name, str(j.get("old", ""))):
        return G._err(403, "the current password is wrong", "forbidden")
    try:
        A.password_set(name, j.get("new"))
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    A.sessions_delete(name)
    return session_response(request, name, {"changed": True})


async def keys(request):
    """GET /v1/me/keys; POST {"label"}: a new API key, shown once; DELETE /v1/me/keys/{id}."""
    if not G._authorized(request):
        return G._err(401, "sign in first", "auth")
    name = request.state.acc["name"]
    if name == "admin":
        return G._err(400, "the built-in admin has only the master key file; create your own admin account for more keys", "bad_request")
    if request.method == "GET":
        return JSONResponse({"keys": A.key_list(name)})
    if request.method == "DELETE":
        ok = A.key_delete(name, request.path_params["kid"])
        return JSONResponse({"deleted": True}) if ok else G._err(404, "no such key", "not_found")
    if len(A.key_list(name)) >= 50:
        return G._err(400, "at most 50 keys per account", "bad_request")
    j = await G._json(request) or {}
    return JSONResponse({"key": A.key_create(name, str(j.get("label") or "key")[:60])})


# ---------- single sign-on: OpenID Connect, authorization code flow with PKCE ----------
def _sealed(state, verifier, t):
    return hmac.new(_seal, f"{state}.{verifier}.{t}".encode(), hashlib.sha256).hexdigest()


async def _oidc(s):
    if (p := _provider.get(s["issuer"])) and p[0] > time.time() - 600:
        return p[1]
    async with httpx.AsyncClient(timeout=15) as c:
        d = (await c.get(s["issuer"] + "/.well-known/openid-configuration")).raise_for_status().json()
    if d.get("issuer", "").rstrip("/") != s["issuer"]:
        raise ValueError("the provider reports a different issuer")
    _provider.clear()
    _provider[s["issuer"]] = (time.time(), d)
    return d


def _sso_fail(msg):
    return RedirectResponse("/login?" + urlencode({"error": msg}), status_code=303)


async def sso_login(request):
    s = A.settings()["sso"]
    if not s.get("enabled"):
        return _sso_fail("single sign-on is off")
    try:
        d = await _oidc(s)
    except (httpx.HTTPError, ValueError, KeyError):
        return _sso_fail("the sign-on provider is not reachable")
    state, verifier, now = secrets.token_urlsafe(24), secrets.token_urlsafe(48), int(time.time())
    q = {"response_type": "code", "client_id": s["client_id"], "redirect_uri": s["public_url"] + "/sso/callback", "scope": "openid email profile",
         "state": state, "code_challenge_method": "S256",
         "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()}
    r = RedirectResponse(d["authorization_endpoint"] + ("&" if "?" in d["authorization_endpoint"] else "?") + urlencode(q), status_code=303)
    r.set_cookie("llm_sso_state", f"{state}.{verifier}.{now}.{_sealed(state, verifier, now)}",      # kept by the browser, so nobody can fill up the server with sign-ins
                  max_age=600, httponly=True, samesite="lax", secure=_https(request), path="/sso")
    return r


async def sso_callback(request):
    s, q = A.settings()["sso"], request.query_params
    state = q.get("state", "")
    was, verifier, t, seal = ([*request.cookies.get("llm_sso_state", "").split("."), "", "", "", ""])[:4]
    if not s.get("enabled") or not state or not secrets.compare_digest(seal.encode(), _sealed(was, verifier, t).encode()) or int(t) < time.time() - 600 or not secrets.compare_digest(
            was.encode(), state.encode()) or state in used:
        return _sso_fail("the sign-in expired; try again")
    for k in [k for k, x in used.items() if x < time.time() - 600]:
        del used[k]
    used[state] = time.time()
    if not q.get("code"):
        return _sso_fail("the provider refused the sign-in")
    try:
        d = await _oidc(s)
        async with httpx.AsyncClient(timeout=15) as c:
            form = {"grant_type": "authorization_code", "code": q["code"], "redirect_uri": s["public_url"] + "/sso/callback",
                    "client_id": s["client_id"], "code_verifier": verifier}
            if s.get("client_secret"):
                form["client_secret"] = C.secret(s["client_secret"])
            tok = (await c.post(d["token_endpoint"], data=form)).raise_for_status().json()
            # identity comes from the provider itself over TLS, so no token signature has to be trusted here
            u = (await c.get(d["userinfo_endpoint"], headers={"Authorization": "Bearer " + tok["access_token"]})).raise_for_status().json()
        sub = f"{s['issuer']}|{u['sub']}"
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return _sso_fail("the provider did not confirm the sign-in")
    email = str(u.get("email") or "").lower()
    if s["allowed_domains"] and (u.get("email_verified") is not True or email.rpartition("@")[2] not in s["allowed_domains"]):
        return _sso_fail("this email address may not sign in here")
    name = A.by_sso(sub)
    if name is None:
        if not s.get("create_accounts", True):
            return _sso_fail("no account for you yet; ask the admin")
        # always a new account: never attached to an existing one because of an equal name or email
        base = re.sub(r"[^a-z0-9_.-]", "-", str(u.get("preferred_username") or email or "user").lower().split("@")[0]).strip("-._")[:32] or "user"
        for i in range(1, 1000):
            name = base if i == 1 else f"{base}-{i}"
            try:
                A.create(name, "user", "single sign-on", email=email or None, sso_sub=sub, with_key=False,
                         pending=A.settings()["registration"] != "open" and not (
                             u.get("email_verified") is True and email.rpartition("@")[2] in A.settings()["auto_approve_domains"]))
                break
            except ValueError:
                continue
    if A.is_pending(name):
        return _sso_fail("your account is waiting for an admin to approve it")
    if A.account(name) is None:
        return _sso_fail("this account is disabled")
    r = session_response(request, name, redirect="/")
    r.delete_cookie("llm_sso_state", path="/sso")
    return r


async def options(request):
    """What the sign-in page may offer. Public."""
    s = A.settings()
    return JSONResponse({"registration": s["registration"] != "closed" or bool(A.invite_list()), "approval": s["registration"] == "approve", "sso": s["sso"].get("label") or "single sign-on" if s["sso"].get("enabled") else None,
                         "has_admin": A.has_admin()})


routes = [
    Route("/v1/login", login, methods=["POST"]), Route("/v1/logout", logout, methods=["POST"]), Route("/v1/login/options", options),
    Route("/v1/register", register, methods=["POST"]), Route("/v1/me/password", password, methods=["POST"]),
    Route("/v1/me/keys", keys, methods=["GET", "POST"]), Route("/v1/me/keys/{kid}", keys, methods=["DELETE"]),
    Route("/sso/login", sso_login), Route("/sso/callback", sso_callback),
]
