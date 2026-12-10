
from flask import Flask, request, Response, redirect
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, quote, urlencode
import socket
import ipaddress
import re
import uuid

app = Flask(__name__)

sessions = {}

HOME = "https://www.startpage.com/do/mypage.pl?prfe=9b706ede041a0ad0a9fe8fae9a602ee0d9471859ced1c11030908424d7204778948bf75accb9e95f847a4afba996effb7b67f3a527997fba1311aa09fea980becabe97928431b84e4580e0e2718f1cfa"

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


def rewrite_html(content, base):
    soup = BeautifulSoup(content, "html.parser")

    for tag in soup.find_all("meta"):
        if tag.get("http-equiv", "").lower() == \
                "content-security-policy":
            tag.decompose()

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

    # IMPORTANT: Rewrite forms separately.
    # This fixes Google's search form.
    for form in soup.find_all("form"):
        action = form.get("action") or base
        destination = urljoin(base, action)

        form["action"] = (
            "/submit?target=" + quote(destination, safe="")
        )

        form.attrs.pop("target", None)

    for tag in soup.find_all(style=True):
        tag["style"] = rewrite_css(tag["style"], base)

    for tag in soup.find_all("style"):
        if tag.string:
            tag.string.replace_with(
                rewrite_css(tag.string, base)
            )

    return str(soup)


def make_upstream_response(target, method="GET", data=None):
    sid, session = get_session()

    check_host(urlparse(target).hostname)

    if method == "POST":
        upstream = session.post(
            target,
            data=data,
            timeout=25,
            allow_redirects=True
        )
    else:
        upstream = session.get(
            target,
            timeout=25,
            allow_redirects=True
        )

    # Check the final destination too.
    check_host(urlparse(upstream.url).hostname)

    content_type = upstream.headers.get(
        "Content-Type", "application/octet-stream"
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


@app.route("/")
def home():
    return redirect(proxy_url(HOME))


@app.route("/navigate")
def navigate():
    query = request.args.get("q", "").strip()

    if not query:
        return redirect("/")

    # Detect a URL or perform a Google search.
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


@app.route("/submit", methods=["GET", "POST"])
def submit():
    target = request.values.get("target", "").strip()

    if not target and request.method == "GET" and "q" in request.args:
        target = "https://www.google.com/search?" + request.query_string.decode()
        return redirect(proxy_url(target))

    try:
        target = normalize_url(target)

        if request.method == "GET":
            # Keep existing URL parameters and append form fields.
            params = request.args.to_dict(flat=False)
            params.pop("target", None)

            parsed = urlparse(target)
            from urllib.parse import parse_qsl, urlunparse

            existing = parse_qsl(parsed.query, keep_blank_values=True)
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

        else:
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


if __name__ == "__main__":
    print("=" * 40)
    print("PyProxy")
    print("http://127.0.0.1:5000")
    print("Default homepage: Google")
    print("=" * 40)

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
        threaded=True
    )
