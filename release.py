#!/usr/bin/env python3
#
# SPDX-FileCopyrightText: 2026 Langsdorff
# SPDX-License-Identifier: Apache-2.0
#

import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import zipfile

REPO = "s5e3830-dev/ota"
ROOT = os.path.dirname(os.path.abspath(__file__))
WIKI = "https://github.com/s5e3830-dev/android_device_samsung_a14/wiki"
DEVICES = {
    "a14": ("Galaxy A14 4G (SM-A145F / SM-A145M)", "SM-A145F / SM-A145M", "a13", "Installation-A14"),
    "a13": ("Galaxy A13 4G (SM-A135F / SM-A135M)", "SM-A135F / SM-A135M", "a14", "Installation-A13"),
}


def metadata(path):
    with zipfile.ZipFile(path) as z:
        text = z.read("META-INF/com/android/metadata").decode()
    return dict(l.split("=", 1) for l in text.splitlines() if "=" in l)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def entry(path, tag, version, rtype, m=None):
    if m is None:
        m = metadata(path)
    name = os.path.basename(path)
    return {
        "datetime": int(m["post-timestamp"]),
        "type": rtype,
        "version": version,
        "files": [{
            "filename": name,
            "os_patch_level": m.get("post-security-patch-level"),
            "os_sdk_level": int(m["post-sdk-level"]),
            "sha256": sha256(path),
            "size": os.path.getsize(path),
            "url": f"https://github.com/{REPO}/releases/download/{tag}/{name}",
        }],
    }


def pixelos_entry(path, tag, version, m):
    name = os.path.basename(path)
    props = m.get("ota-property-files", "").strip()
    if "metadata.pb:" not in props:
        raise SystemExit(f"incremental zip missing metadata.pb in ota-property-files: {props!r}")
    pre_incr = m.get("pre-build-incremental", "").strip()
    if not pre_incr:
        raise SystemExit("incremental zip missing pre-build-incremental")
    return {
        "datetime": int(m["post-timestamp"]),
        "version": version,
        "incremental": [{
            "filename": name,
            "os_patch_level": m.get("post-security-patch-level"),
            "os_sdk_level": int(m["post-sdk-level"]),
            "ota_property_files": props,
            "pre_build_incremental": pre_incr,
            "sha256": sha256(path),
            "size": os.path.getsize(path),
            "url": f"https://github.com/{REPO}/releases/download/{tag}/{name}",
        }],
    }


def prepend_changelog(cpath, device, day, incr, text):
    if not text or not text.strip():
        return
    os.makedirs(os.path.dirname(cpath), exist_ok=True)
    head, rest = f"# {device} changelog\n", ""
    if os.path.exists(cpath):
        with open(cpath) as f:
            old = f.read()
        if old.startswith(head):
            rest = old[len(head):].lstrip("\n")
        else:
            rest = old
    with open(cpath, "w") as f:
        f.write(f"{head}\n## {day} ({incr})\n\n{text.strip()}\n" + (f"\n{rest}" if rest else ""))


def handle_pixelos(inc_path, tag, changelog):
    name = os.path.basename(inc_path)
    r = re.match(r"^PixelOS_([a-z0-9]+)-([\d.]+)-\d+(?:-\d+)?-incremental-[^.]+\.zip$", name)
    if not r:
        raise SystemExit(f"unexpected PixelOS file name: {name}")
    device, version = r.groups()
    m = metadata(inc_path)
    incr = m["post-build-incremental"]
    if not tag:
        tag = f"pixelos-17-{device}-{incr}"

    item = pixelos_entry(inc_path, tag, version, m)
    new_sha = item["incremental"][0]["sha256"]

    pdir = os.path.join(ROOT, "pixelos")
    os.makedirs(pdir, exist_ok=True)
    fpath = os.path.join(pdir, f"{device}.json")
    existing = []
    if os.path.exists(fpath):
        with open(fpath) as f:
            existing = json.load(f)

    # Keep prior entries so devices that skipped a release chain A -> B -> C.
    merged = [
        e for e in existing
        if not (e.get("incremental") and e["incremental"][0].get("sha256") == new_sha)
    ]
    merged.append(item)
    merged.sort(key=lambda e: int(e["datetime"]))
    with open(fpath, "w") as f:
        json.dump(merged, f, indent=2)
        f.write("\n")

    day = datetime.datetime.fromtimestamp(int(m["post-timestamp"]), datetime.timezone.utc).strftime("%Y-%m-%d")
    prepend_changelog(os.path.join(ROOT, "changelog", f"pixelos-{device}.md"), f"pixelos {device}", day, incr, changelog)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("full", help="full ota zip (or incremental zip with --pixelos)")
    p.add_argument("--incremental", help="incremental ota zip from the previous build")
    p.add_argument("--recovery", help="lineage-<device>-recovery.tar.md5 for odin")
    p.add_argument("--changelog", help="text prepended to changelog/<device>.md")
    p.add_argument("--pixelos", action="store_true", help="update pixelos/<device>.json incremental chain")
    p.add_argument("--tag", help="release tag override for --pixelos")
    a = p.parse_args()

    if a.pixelos:
        handle_pixelos(a.full, a.tag, a.changelog)
        return

    name = os.path.basename(a.full)
    r = re.match(r"lineage-([\d.]+)-\d+-(\w+)-(\w+)\.zip$", name)
    if not r:
        raise SystemExit(f"unexpected file name: {name}")
    version, rtype, device = r.groups()

    m = metadata(a.full)
    incr = m["post-build-incremental"]
    tag = f"{device}-{incr}"

    full = entry(a.full, tag, version, rtype, m)
    with open(os.path.join(ROOT, f"{device}.json"), "w") as f:
        json.dump([full], f, indent=2)
        f.write("\n")

    ddir = os.path.join(ROOT, device)
    if os.path.isdir(ddir):
        for old in glob.glob(os.path.join(ddir, "*.json")):
            os.remove(old)

    if a.incremental:
        im = metadata(a.incremental)
        if im.get("post-build-incremental") != incr:
            raise SystemExit("incremental target does not match the full ota")
        pre_incr = im.get("pre-build-incremental")
        if not pre_incr:
            raise SystemExit("incremental zip missing pre-build-incremental")
        os.makedirs(ddir, exist_ok=True)
        inc = entry(a.incremental, tag, version, rtype, im)
        with open(os.path.join(ddir, f"{pre_incr}.json"), "w") as f:
            json.dump([inc], f, indent=2)
            f.write("\n")

    if a.changelog and a.changelog.strip():
        cdir = os.path.join(ROOT, "changelog")
        os.makedirs(cdir, exist_ok=True)
        cpath = os.path.join(cdir, f"{device}.md")
        head, rest = f"# {device} changelog\n", ""
        if os.path.exists(cpath):
            with open(cpath) as f:
                old = f.read()
            if old.startswith(head):
                rest = old[len(head):].lstrip("\n")
            else:
                rest = old
        day = datetime.datetime.fromtimestamp(int(m["post-timestamp"]), datetime.timezone.utc).strftime("%Y-%m-%d")
        with open(cpath, "w") as f:
            f.write(f"{head}\n## {day} ({incr})\n\n{a.changelog.strip()}\n" + (f"\n{rest}" if rest else ""))

    name, model, other, page = DEVICES[device]
    base = f"https://github.com/{REPO}/releases/download/{tag}"
    rec = f"lineage-{device}-recovery.tar.md5"
    dpath = os.path.join(ROOT, "download", f"{device}.md")
    rec_url = f"{base}/{rec}"
    if not a.recovery:
        rec_url = None
        if os.path.exists(dpath):
            with open(dpath) as f:
                r = re.search(r"^1\. Recovery: \[[^\]]+\]\(([^)]+)\)", f.read(), re.M)
            if r:
                rec_url = r.group(1)
        if not rec_url:
            raise SystemExit("no recovery in this release and no previous recovery link")
    os.makedirs(os.path.dirname(dpath), exist_ok=True)
    with open(dpath, "w") as f:
        f.write(f"# Download for {name}\n\n"
                f"**Only for {model}.** Not your phone? Go back to {WIKI}\n\n"
                f"Latest build: `{os.path.basename(a.full)}`\n\n"
                f"1. Recovery: [{rec}]({rec_url})\n"
                f"2. ROM: [{os.path.basename(a.full)}]({base}/{os.path.basename(a.full)})\n\n"
                f"Installation: {WIKI}/{page}\n\n"
                f"Already on LineageOS? You dont need these, update from Settings > System > Updater.\n")
    notes = (f"**Only for {model}. Do not flash on any other phone, "
             f"Other phone: https://github.com/{REPO}/blob/main/download/{other}.md**\n\n"
             f"Installation: {WIKI}/{page}\n"
             f"Updating: {WIKI}/Updating")
    assets = [a.full] + [x for x in (a.incremental, a.recovery) if x]
    print(f"gh release create {tag} " + " ".join(assets)
          + f" -R {REPO} -t '{name} {version} {m['post-build-incremental']}' --latest=false"
          + f" -n {json.dumps(notes)}")


if __name__ == "__main__":
    main()
