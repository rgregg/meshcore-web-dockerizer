#!/usr/bin/env python3
import os
import re
import sys
import shutil
import zipfile
import tempfile
import subprocess
from urllib.parse import urljoin, urlparse
import posixpath
from html.parser import HTMLParser
import urllib.request

BASE_URL = "https://files.liamcottle.net/MeshCore/"
# Configure your Docker Hub repo, image name, and tag style
DOCKER_REPO = os.environ.get("DOCKER_REPO", "rgregg/meshcore-web")
# Platforms to build for (single-arch default; set multi-arch in CI)
PLATFORMS = os.environ.get("PLATFORMS", "linux/amd64,linux/arm64,linux/386")
# State file to remember last published version
STATE_FILE = os.environ.get("STATE_FILE", ".meshcore_last_version")
# Optional: prefix for the tag (empty by default)
TAG_PREFIX = os.environ.get("TAG_PREFIX", "")  # e.g. "meshcore-"

# If you prefer the script to docker login for you, set DOCKERHUB_USERNAME/DOCKERHUB_TOKEN
DOCKERHUB_USERNAME = os.environ.get("DOCKERHUB_USERNAME")
DOCKERHUB_TOKEN = os.environ.get("DOCKERHUB_TOKEN")

VERSION_SEGMENT_RE = re.compile(r"^v\d+\.\d+\.\d+$")
WEB_ZIP_RE = re.compile(r"-web\.zip$", re.IGNORECASE)

class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)

def fetch_hrefs(url: str):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "meshcore-watcher/1.0 (+https://example.org)"
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    p = LinkParser()
    p.feed(html)
    return p.hrefs

def list_versions():
    hrefs = fetch_hrefs(BASE_URL)

    version_dirs = []
    for h in hrefs:
        # Normalize to absolute URL for consistent parsing
        abs_url = urljoin(BASE_URL, h)
        # Take the last non-empty path segment, e.g., "v1.33.0"
        path = urlparse(abs_url).path.rstrip("/")
        seg = posixpath.basename(path)
        if VERSION_SEGMENT_RE.match(seg):
            version_dirs.append(seg)

    # Sort by semantic version (descending)
    def vkey(v):
        parts = v.lstrip("v").split(".")
        return tuple(int(x) for x in parts)

    version_dirs = sorted(set(version_dirs), key=vkey, reverse=True)
    return version_dirs

def latest_web_zip(version: str):
    vurl = urljoin(BASE_URL, version + "/")
    hrefs = fetch_hrefs(vurl)

    web_zips = []
    for h in hrefs:
        abs_url = urljoin(vurl, h)
        if WEB_ZIP_RE.search(abs_url):
            web_zips.append(abs_url)

    if not web_zips:
        raise RuntimeError(f"No *-web.zip found in {vurl}")

    web_zips.sort()
    return web_zips[0]

def read_last_version():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return f.read().strip()
    return ""

def write_last_version(v: str):
    with open(STATE_FILE, "w") as f:
        f.write(v)

def docker_login_if_needed():
    if DOCKERHUB_USERNAME and DOCKERHUB_TOKEN:
        print("Logging into Docker Hub...")
        proc = subprocess.run(
            ["docker", "login", "-u", DOCKERHUB_USERNAME, "--password-stdin"],
            input=DOCKERHUB_TOKEN.encode("utf-8"),
            check=True,
        )

def ensure_buildx_bootstrap():
    # Try to ensure buildx is usable (no-op if Docker Desktop already set it up)
    try:
        subprocess.run(["docker", "buildx", "inspect", "--bootstrap"], check=True)
    except subprocess.CalledProcessError:
        subprocess.run(["docker", "buildx", "create", "--use"], check=True)
        subprocess.run(["docker", "buildx", "inspect", "--bootstrap"], check=True)

def build_and_push(version: str, web_dir: str):
    tag = f"{TAG_PREFIX}{version}"
    image = f"{DOCKER_REPO}:{tag}"
    latest = f"{DOCKER_REPO}:latest"

    print(f"Building {image} for {PLATFORMS} ...")
    build_cmd = [
        "docker", "buildx", "build",
        "--platform", PLATFORMS,
        "-t", image,
        "-t", latest,
        "--push",                      # push directly (recommended for multi-arch)
        ".",
    ]
    # Build context: Dockerfile expects ./web
    # Make sure cwd contains Dockerfile and web/
    cwd = os.getcwd()
    # We’ll temporarily copy web_dir to ./web
    temp_web = os.path.join(cwd, "web")
    if os.path.exists(temp_web):
        shutil.rmtree(temp_web)
    shutil.copytree(web_dir, temp_web)

    try:
        ensure_buildx_bootstrap()
        docker_login_if_needed()
        subprocess.run(build_cmd, check=True)
    finally:
        shutil.rmtree(temp_web, ignore_errors=True)

    print(f"Pushed {image} and {latest}")

def main():
    versions = list_versions()
    if not versions:
        print("No versions found.", file=sys.stderr)
        sys.exit(1)

    newest = versions[0]
    last = read_last_version()

    if newest == last:
        print(f"No new version. Latest = {newest}")
        return

    print(f"New version detected: {newest} (previous: {last or 'none'})")
    zip_url = latest_web_zip(newest)
    print(f"Downloading {zip_url} ...")

    with tempfile.TemporaryDirectory() as td:
        zip_path = os.path.join(td, "site.zip")
        urllib.request.urlretrieve(zip_url, zip_path)

        web_dir = os.path.join(td, "web")
        os.makedirs(web_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(web_dir)

        # Build & push
        build_and_push(newest, web_dir)

    # Update state after successful push
    write_last_version(newest)
    print("Done.")

if __name__ == "__main__":
    main()