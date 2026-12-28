"""Bounded employer adapters. Optional platforms require documented permission."""
import re
import time

from applypilot.discovery.public_ats import ROLE, board_endpoint, normalize, plain
from applypilot.discovery.registry import valid
from applypilot.discovery.board_adapters import query_slice
from applypilot.jobgetter_policy import assess, identity_keys


def get_json(client, url, params=None):
    response = client.get(url, params=params)
    response.raise_for_status()
    return response.json()


def suitable(job, policy):
    return bool(ROLE.search(job.get("title") or "")) and assess(job, policy)["state"] != "reject"


def normalize_ashby(token, data):
    for item in data["jobs"]:
        if item.get("isListed") is not True:
            continue
        loc = "; ".join([item.get("location") or ""] +
                        [x.get("location") or "" for x in item.get("secondaryLocations") or []])
        if item.get("isRemote"):
            loc += " Remote"
        elif item.get("workplaceType"):
            loc += " " + item["workplaceType"]
        yield {"url": item.get("jobUrl"), "application_url": item.get("applyUrl"),
               "title": item.get("title"), "location": loc, "salary": None,
               "full_description": item.get("descriptionPlain") or plain(item.get("descriptionHtml")),
               "site": "ashby:" + token, "posted_at": item.get("publishedAt")}


def normalize_bamboo(token, data):
    for item in data["result"]:
        id_ = str(item.get("id") or "")
        if not id_.isdigit():
            continue
        loc = item.get("location") or {}
        ats = item.get("atsLocation") or {}
        location = ", ".join(dict.fromkeys(str(x) for x in (loc.get("city"), loc.get("state"),
                              ats.get("city"), ats.get("province"), ats.get("country")) if x))
        if item.get("isRemote"):
            location += " Remote"
        yield {"url": f"https://{token}.bamboohr.com/careers/{id_}", "title": item.get("jobOpeningName"),
               "location": location, "salary": None, "full_description": "",
               "site": "bamboohr:" + token, "listing_only": True}


def normalize_recruitee(token, data):
    for item in data["offers"]:
        loc = "; ".join(str(x.get("name") or "") for x in item.get("locations") or []) or item.get("location") or ""
        if item.get("remote") is True:
            loc += " Remote"
        if item.get("hybrid") is True:
            loc += " Hybrid"
        desc = plain(item.get("description")) + "\n" + plain(item.get("requirements"))
        yield {"url": item.get("careers_url"), "title": item.get("title"),
               "location": loc, "salary": None, "full_description": desc.strip(),
               "site": "recruitee:" + token, "listing_only": True}


def workday(client, token, cfg, attempt, policy, existing, sleep):
    tenant, shard, site = token.split("/")
    host = f"https://{tenant}.{shard}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{tenant}/{site}"
    query = query_slice(cfg, attempt, 1)[0]
    jobs = []
    details = 0
    for offset in (0, 20):
        response = client.post(api + "/jobs", json={"appliedFacets": {}, "limit": 20,
                                                  "offset": offset, "searchText": query})
        response.raise_for_status()
        postings = response.json()["jobPostings"]
        for item in postings:
            path = item.get("externalPath") or ""
            # Only fixed-vendor, absolute-path job references. No arbitrary URLs.
            if not re.fullmatch(r"/job/[A-Za-z0-9_./%~-]+", path) or ".." in path.split("/"):
                continue
            job = {"url": host + "/" + site + path, "title": item.get("title"),
                   "location": item.get("locationsText"), "salary": None,
                   "site": "workday:" + token, "full_description": "", "listing_only": True, "posted_at": item.get("postedOn")}
            if item.get("remoteType") and "remote" in item["remoteType"].lower():
                job["location"] = (job["location"] or "") + " Remote"
            if not suitable(job, policy):
                continue
            if identity_keys(job) & existing:
                jobs.append(job)
                continue
            if details < 10:
                sleep(1)
                info = get_json(client, api + path)["jobPostingInfo"]
                details += 1
                job["full_description"] = plain(info.get("jobDescription"))
                job["posted_at"] = info.get("postedOn") or job.get("posted_at")
                if info.get("externalUrl"):
                    job["application_url"] = info["externalUrl"]
            jobs.append(job)
        if len(postings) < 20:
            break
        sleep(1)
    return jobs


def smartrecruiters(client, token, policy, existing, sleep):
    base = f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
    data = get_json(client, base, {"limit": 100, "offset": 0})
    rows = []
    details = 0
    for item in data["content"]:
        id_ = str(item.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", id_):
            continue
        loc = item.get("location") or {}
        location = loc.get("fullLocation") or ", ".join(str(x) for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
        if loc.get("remote"):
            location += " Remote"
        job = {"url": f"https://jobs.smartrecruiters.com/{token}/{id_}", "title": item.get("name"),
               "location": location, "salary": None, "site": "smartrecruiters:" + token, "posted_at": item.get("releasedDate"),
               "full_description": "", "listing_only": True}
        if not suitable(job, policy):
            continue
        if not identity_keys(job) & existing and details < 10:
            sleep(1)
            detail = get_json(client, base + "/" + id_)
            sections = (detail.get("jobAd") or {}).get("sections") or {}
            job["full_description"] = "\n".join(plain(x.get("text")) for x in sections.values() if isinstance(x, dict))
            details += 1
        rows.append(job)
    return rows


def fetch_employer(client, provider, token, cfg, attempt, policy, existing, sleep=time.sleep):
    if not valid(provider, token):
        raise ValueError("Invalid employer identity")
    if provider in ("greenhouse", "lever", "lever_eu"):
        original = "lever" if provider == "lever_eu" else provider
        url, params = board_endpoint(original, token)
        if provider == "lever_eu":
            url = url.replace("api.lever.co", "api.eu.lever.co")
        jobs = list(normalize(original, token, get_json(client, url, params)))
        for job in jobs:
            job["site"] = provider + ":" + token
            job["listing_only"] = True
        return jobs
    if provider == "workday":
        return workday(client, token, cfg, attempt, policy, existing, sleep)
    if provider == "smartrecruiters":
        return smartrecruiters(client, token, policy, existing, sleep)
    if provider == "ashby":
        return list(normalize_ashby(token, get_json(client, f"https://api.ashbyhq.com/posting-api/job-board/{token}")))
    if provider == "bamboohr":
        return list(normalize_bamboo(token, get_json(client, f"https://{token}.bamboohr.com/careers/list")))
    if provider == "recruitee":
        return list(normalize_recruitee(token, get_json(client, f"https://{token}.recruitee.com/api/offers/")))
    raise ValueError("Employer platform is recognition-only")
