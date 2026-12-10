
from flask import Flask, request, Response, redirect
import requests
from bs4 import BeautifulSoup
from urllib.parse import (
    urljoin, urlparse, quote, urlencode,
    parse_qsl, urlunparse
)
import socket
import ipaddress
import re
import uuid
import json
import base64

app = Flask(__name__)

sessions = {}

HOME = "https://www.startpage.com/do/mypage.pl?prfe=9b706ede041a0ad0a9fe8fae9a602ee0d9471859ced1c11030908424d7204778948bf75accb9e95f847a4afba996effb7b67f3a527997fba1311aa09fea980becabe97928431b84e4580e0e2718f1cfa"


# --------------------------------------------------
# JAVASCRIPT COMPATIBILITY LAYER
# --------------------------------------------------

JS_SHIM = r"""
(function () {
    "use strict";

    if (window.__PYPROXY_INSTALLED__) return;
    window.__PYPROXY_INSTALLED__ = true;

    const upstreamBase = document.currentScript &&
        document.currentScript.dataset.base;

    const base = upstreamBase || window.__PYPROXY_BASE__ ||
        document.baseURI;

    window.__PYPROXY_BASE__ = base;

    function resolveURL(value) {
        const url = new URL(value, window.__PYPROXY_BASE__);

        if (!["http:", "https:"].includes(url.protocol)) {
            return value;
        }

        // Already a local proxy endpoint.
        if (
            url.origin === location.origin &&
            (
                url.pathname === "/request" ||
                url.pathname === "/fetch" ||
                url.pathname === "/submit"
            )
        ) {
            return value;
        }

        return "/request?url=" + encodeURIComponent(url.href);
    }

    function encodeHeaders(headers) {
        const object = {};

        new Headers(headers || {}).forEach((value, key) => {
            object[key] = value;
        });

        const json = JSON.stringify(object);

        return btoa(
            unescape(encodeURIComponent(json))
        );
    }

    // --------------------------------------------------
    // FETCH SUPPORT
    // --------------------------------------------------

    const originalFetch = window.fetch.bind(window);

    window.fetch = async function (input, init = {}) {
        let url;
        let method;
        let headers;
        let body;

        if (input instanceof Request) {
            url = input.url;
            method = init.method || input.method;
            headers = new Headers(input.headers);

            if (init.headers) {
                new Headers(init.headers).forEach((v, k) => {
                    headers.set(k, v);
                });
            }

            if (init.body !== undefined) {
                body = init.body;
            } else if (!["GET", "HEAD"].includes(method.toUpperCase())) {
                body = await input.clone().arrayBuffer();
            }
        } else {
            url = input instanceof URL ? input.href : String(input);
            method = init.method || "GET";
            headers = new Headers(init.headers || {});
            body = init.body;
        }

        const target = resolveURL(url);

        if (target === url && !/^https?:/i.test(url)) {
            return originalFetch(input, init);
        }

        const proxyHeaders = encodeHeaders(headers);

        const options = {
            method: method,
            headers: {
                "X-PyProxy-Headers": proxyHeaders
            },
            redirect: "follow"
        };

        if (body !== undefined &&
            !["GET", "HEAD"].includes(method.toUpperCase())) {
            options.body = body;
        }

        return originalFetch(target, options);
    };


    // --------------------------------------------------
    // XMLHttpRequest / AJAX SUPPORT
    // --------------------------------------------------

    const OriginalXHR = window.XMLHttpRequest;

    window.XMLHttpRequest = function () {
        const xhr = new OriginalXHR();

        const originalOpen = xhr.open;
        const originalSend = xhr.send;
        const originalSetHeader = xhr.setRequestHeader;

        let originalURL = "";
        let method = "GET";
        let customHeaders = {};

        xhr.open = function (m, url, async, user, password) {
            method = String(m).toUpperCase();
            originalURL = String(url);
            customHeaders = {};

            const proxied = resolveURL(originalURL);

            return originalOpen.call(
                xhr,
                method,
                proxied,
                async !== false,
                user,
                password
            );
        };

        xhr.setRequestHeader = function (name, value) {
            customHeaders[name] = value;
        };

        xhr.send = function (body) {
            originalSetHeader.call(
                xhr,
                "X-PyProxy-Headers",
                encodeHeaders(customHeaders)
            );

            return originalSend.call(xhr, body);
        };

        return xhr;
    };


    // Preserve the original prototype and constants.
    window.XMLHttpRequest.prototype = OriginalXHR.prototype;

    Object.keys(OriginalXHR).forEach(key => {
        try {
            window.XMLHttpRequest[key] = OriginalXHR[key];
        } catch (_) {}
    });

})();
"""


# --------------------------------------------------
# MAIN HTML
# --------------------------------------------------

HTML = """
<!DOCTYPE html>
<html>
<head>
<title>PyProxy</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
* { box-sizing:border-box }
body {
    margin:0;
    background:#101116;
    color:#eee;
    font-family:Arial,sans-serif;
}
header {
    padding:18px 25px;
    background:#171923;
    border-bottom:1px solid #303341;
    color:#9baaff;
    font-size:21px;
    font-weight:bold;
}
main {
    max-width:750px;
    margin:13vh auto;
    padding:20px;
}
h1 { font-size:45px; }
p { color:#999eaf; }
form { display:flex; gap:10px; }
input {
    flex:1;
    min-width:0;
    padding:16px;
    background:#20232f;
    border:1px solid #383b4c;
    border-radius:10px;
    color:white;
    font-size:15px;
}
button {
    background:#7888ff;
    border:0;
    border-radius:10px;
    padding:0 25px;
    font-weight:bold;
    cursor:pointer;
}
small { color:#777; display:block; margin-top:20px; }
@media(max-width:500px) {
    form { flex-direction:column; }
    button { padding:15px; }
}
</style>
</head>
<body>
<header>PyProxy</header>
<main>
<h1>PyProxy Browser</h1>
<p>Search Google or enter a website address.</p>
<form action="/navigate" method="GET">
<input name="q" placeholder="Search Google or enter URL"
       value="" autofocus required>
<button>GO →</button>
</form>
<small>Local Python web proxy</small>
</main>
</body>
</html>
"""


# --------------------------------------------------
# URL HANDLING
# --------------------------------------------------

def normalize_url(url):
    url = (url or "").strip()

    if not url:
        raise ValueError("Empty URL")

    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise ValueError("Invalid protocol")

    if not parsed.hostname:
        raise ValueError("Invalid hostname")

    if parsed.port and parsed.port not in (80, 443):
        raise ValueError("Unsupported port")

    return url


def check_host(host):
    if not host:
        raise ValueError("Missing hostname")

    addresses = socket.getaddrinfo(
        host, None, type=socket.SOCK_STREAM
    )

    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])

        if not ip.is_global:
            raise ValueError("Private destinations are blocked")


def get_session():
    sid = request.cookies.get("pyproxy_sid")

    if not sid or sid not in sessions:
        sid = uuid.uuid4().hex
        sessions[sid] = requests.Session()

    session = sessions[sid]

    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
        )
    })

    return sid, session


def proxy_url(url):
    return "/fetch?url=" + quote(url, safe="")


# --------------------------------------------------
# CSS REWRITING
# --------------------------------------------------

def rewrite_css(css, base):
    def replace(match):
        value = match.group(1).strip("\"' ")

        if value.startswith(("data:", "blob:", "#")):
            return match.group(0)

        return "url('" + proxy_url(
            urljoin(base, value)
        ) + "')"

    return re.sub(
        r"url\((.*?)\)",
        replace,
        css,
        flags=re.I
    )


# --------------------------------------------------
# HTML REWRITING
# --------------------------------------------------

def rewrite_html(content, base):
    soup = BeautifulSoup(content, "html.parser")

    # Remove restrictive CSP meta tags.
    for tag in soup.find_all("meta"):
        if tag.get("http-equiv", "").lower() == \
                "content-security-policy":
            tag.decompose()

    # Set the original upstream base URL.
    base_tag = soup.find("base")

    if base_tag:
        base_tag["href"] = base
    else:
        base_tag = soup.new_tag("base", href=base)
        if soup.head:
            soup.head.insert(0, base_tag)

    attributes = {
        "a": ["href"],
        "img": ["src"],
        "script": ["src"],
        "link": ["href"],
        "iframe": ["src"],
        "source": ["src"],
        "video": ["src", "poster"],
        "audio": ["src"]
    }

    for tag_name, attrs in attributes.items():
        for tag in soup.find_all(tag_name):
            for attr in attrs:
                value = tag.get(attr)

                if not value:
                    continue

                if value.startswith((
                    "#", "data:", "blob:",
                    "javascript:", "mailto:", "tel:"
                )):
                    continue

                tag[attr] = proxy_url(
                    urljoin(base, value)
                )

    # Rewrite forms.
    for form in soup.find_all("form"):
        action = form.get("action") or base
        destination = urljoin(base, action)

        form["action"] = (
            "/submit?target=" + quote(destination, safe="")
        )

        form.attrs.pop("target", None)

    # Inline CSS.
    for tag in soup.find_all(style=True):
        tag["style"] = rewrite_css(tag["style"], base)

    for tag in soup.find_all("style"):
        if tag.string:
            tag.string.replace_with(
                rewrite_css(tag.string, base)
            )

    # Inject JavaScript before website scripts execute.
    if not soup.head:
        soup.insert(0, soup.new_tag("head"))

    shim = soup.new_tag("script")
    shim.string = (
        "window.__PYPROXY_BASE__ = " +
        json.dumps(base) + ";\n" +
        JS_SHIM
    )

    soup.head.insert(0, shim)

    return str(soup)


# --------------------------------------------------
# UPSTREAM REQUEST ENGINE
# --------------------------------------------------

def make_upstream_response(
    target,
    method="GET",
    data=None,
    headers=None
):
    sid, session = get_session()

    target = normalize_url(target)
    check_host(urlparse(target).hostname)

    safe_headers = {}

    blocked_headers = {
        "host",
        "cookie",
        "origin",
        "referer",
        "content-length",
        "connection",
        "transfer-encoding",
        "x-pyproxy-headers"
    }

    for key, value in (headers or {}).items():
        if key.lower() not in blocked_headers:
            safe_headers[key] = value

    upstream = session.request(
        method=method,
        url=target,
        data=data,
        headers=safe_headers,
        timeout=30,
        allow_redirects=True
    )

    # Check final redirect destination.
    check_host(urlparse(upstream.url).hostname)

    content_type = upstream.headers.get(
        "Content-Type",
        "application/octet-stream"
    )

    body = upstream.content

    if "text/html" in content_type.lower():
        text = body.decode(
            upstream.encoding or "utf-8",
            errors="replace"
        )

        body = rewrite_html(
            text,
            upstream.url
        ).encode("utf-8")

        content_type = "text/html; charset=utf-8"

    elif "text/css" in content_type.lower():
        text = body.decode(
            upstream.encoding or "utf-8",
            errors="replace"
        )

        body = rewrite_css(
            text,
            upstream.url
        ).encode("utf-8")

        content_type = "text/css; charset=utf-8"

    response = Response(
        body,
        status=upstream.status_code,
        content_type=content_type
    )

    response.set_cookie(
        "pyproxy_sid",
        sid,
        httponly=True,
        samesite="Lax"
    )

    return response


# --------------------------------------------------
# DECODE JAVASCRIPT REQUEST HEADERS
# --------------------------------------------------

def get_proxy_headers():
    encoded = request.headers.get(
        "X-PyProxy-Headers", ""
    )

    if not encoded:
        return {}

    try:
        decoded = base64.b64decode(
            encoded
        ).decode("utf-8")

        headers = json.loads(decoded)

        if not isinstance(headers, dict):
            return {}

        return headers

    except Exception:
        return {}


# --------------------------------------------------
# HOME
# --------------------------------------------------

@app.route("/")
def home():
    return redirect(proxy_url(HOME))


# --------------------------------------------------
# NAVIGATION / GOOGLE SEARCH
# --------------------------------------------------

@app.route("/navigate")
def navigate():
    query = request.args.get("q", "").strip()

    if not query:
        return redirect("/")

    if re.match(
        r"^(https?://|www\.)",
        query,
        re.I
    ) or (
        "." in query and " " not in query
    ):
        target = normalize_url(query)
    else:
        target = "https://www.google.com/search?" + urlencode({
            "q": query
        })

    return redirect(proxy_url(target))


# --------------------------------------------------
# FORM SUBMISSIONS
# --------------------------------------------------

@app.route("/submit", methods=["GET", "POST"])
def submit():
    target = request.values.get(
        "target", ""
    ).strip()

    if not target:
        return Response(
            "Missing form destination",
            status=400
        )

    try:
        target = normalize_url(target)

        if request.method == "GET":
            params = request.args.to_dict(flat=False)
            params.pop("target", None)

            parsed = urlparse(target)

            existing = parse_qsl(
                parsed.query,
                keep_blank_values=True
            )

            new_params = [
                (key, value)
                for key, values in params.items()
                for value in values
            ]

            target = urlunparse(
                parsed._replace(
                    query=urlencode(existing + new_params)
                )
            )

            return make_upstream_response(target)

        return make_upstream_response(
            target,
            method="POST",
            data=request.form
        )

    except Exception as e:
        return Response(
            "Form error: " + str(e),
            status=400
        )


# --------------------------------------------------
# NORMAL RESOURCE FETCHING
# --------------------------------------------------

@app.route("/fetch")
def fetch():
    target = request.args.get("url", "")

    try:
        target = normalize_url(target)

        return make_upstream_response(target)

    except requests.RequestException as e:
        return Response(
            "Request failed: " + str(e),
            status=502
        )

    except Exception as e:
        return Response(
            "Invalid URL: " + str(e),
            status=400
        )


# --------------------------------------------------
# JAVASCRIPT API REQUESTS
# --------------------------------------------------

@app.route(
    "/request",
    methods=[
        "GET", "POST", "PUT",
        "PATCH", "DELETE", "HEAD", "OPTIONS"
    ]
)
def javascript_request():
    target = request.args.get("url", "")

    try:
        target = normalize_url(target)

        headers = get_proxy_headers()

        # Preserve binary and JSON request bodies.
        body = request.get_data()

        if request.method in ("GET", "HEAD"):
            body = None

        return make_upstream_response(
            target,
            method=request.method,
            data=body,
            headers=headers
        )

    except requests.RequestException as e:
        return Response(
            "JavaScript request failed: " + str(e),
            status=502
        )

    except Exception as e:
        return Response(
            "JavaScript proxy error: " + str(e),
            status=400
        )


# --------------------------------------------------
# START SERVER
# --------------------------------------------------

if __name__ == "__main__":
    print("=" * 40)
    print("PyProxy")
    print("http://127.0.0.1:5000")
    print("JavaScript compatibility: enabled")
    print("Fetch / XHR: enabled")
    print("GET / POST / PUT / PATCH / DELETE: enabled")
    print("=" * 40)

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
        threaded=True
    )
