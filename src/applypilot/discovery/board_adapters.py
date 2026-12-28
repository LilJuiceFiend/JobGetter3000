"""Broad board adapters. Only use published search interfaces and source links."""
import asyncio
import json
import os
import re

from applypilot.discovery.public_ats import plain

PUBLIC = {"remoteok", "remotive", "jobicy"}
KEYED = {"usajobs", "adzuna"}
JOBSPY = {"indeed", "google", "linkedin", "zip_recruiter", "glassdoor"}


def queries(cfg):
    terms = list(dict.fromkeys(q["query"].strip() for q in cfg.get("queries", []) if q.get("query", "").strip()))
    return terms or ["software engineer"]


def query_slice(cfg, attempt, cap=3):
    terms = queries(cfg)
    offset = (max(0, attempt-1)*cap) % len(terms)
    return [terms[(offset+i) % len(terms)] for i in range(min(cap,len(terms)))]


def normalize_dice(data):
    for item in data["data"]:
        loc = (item.get("jobLocation") or {}).get("displayName") or ""
        loc += " " + " / ".join(item.get("workplaceTypes") or [])
        if item.get("isRemote") and "remote" not in loc.lower():
            loc += " Remote"
        yield {"url": item.get("detailsPageUrl"), "title": item.get("title"),
               "location": loc.strip(), "salary": item.get("salary"), "company": item.get("companyName"),
               "full_description": plain(item.get("summary")), "description_is_excerpt": True, "site": "dice",
               "listing_only": True, "posted_at": item.get("postedDate") or item.get("datePosted")}


def unpack_mcp(result):
    if result.isError:
        raise RuntimeError("Dice MCP search returned an error")
    payload = result.structuredContent
    if isinstance(payload, dict) and "data" in payload:
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("result"), dict):
        return payload["result"]
    for block in result.content:
        if getattr(block, "type", None) == "text":
            try:
                parsed = json.loads(block.text)
            except ValueError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("data"), list):
                return parsed
    raise ValueError("Unexpected Dice MCP response format")


async def dice_async(cfg, attempt):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    rows = []
    locs = cfg.get("locations") or [{"location": "Remote", "remote": True}]
    # Rotate both keywords and locations; do not lock out local opportunities.
    combinations = [(q, loc) for q in queries(cfg) for loc in locs]
    cap = min(4, len(combinations))
    offset = (max(0, attempt-1)*cap) % len(combinations)
    async with asyncio.timeout(75):
        async with streamablehttp_client("https://mcp.dice.com/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for i in range(cap):
                    term, loc = combinations[(offset+i) % len(combinations)]
                    args = {"keyword": term, "jobs_per_page": 50, "posted_date": "SEVEN"}
                    if loc.get("remote"):
                        args["workplace_types"] = ["Remote"]
                    else:
                        args["location"] = loc["location"]
                        args["radius"] = 50
                        args["radius_unit"] = "mi"
                    result = await session.call_tool("search_jobs", args)
                    rows.extend(normalize_dice(unpack_mcp(result)))
                    await asyncio.sleep(1)
    return rows


def dice(cfg, attempt):
    return asyncio.run(dice_async(cfg, attempt))


def normalize_feed(provider, data):
    if provider == "remoteok":
        for item in data:
            if not item.get("id") or not item.get("position"):
                continue
            yield {"url": item.get("url"), "title": item["position"], "company": item.get("company"),
                   "location": (item.get("location") or "") + " Remote",
                   "salary": None, "full_description": plain(item.get("description")),
                   "site": provider, "listing_only": True, "posted_at": item.get("date") or item.get("epoch")}
    elif provider == "remotive":
        for item in data["jobs"]:
            yield {"url": item.get("url"), "title": item.get("title"),
                   "location": (item.get("candidate_required_location") or "") + " Remote",
                   "salary": item.get("salary"), "full_description": plain(item.get("description")),
                   "site": provider, "listing_only": True, "posted_at": item.get("publication_date")}
    elif provider == "jobicy":
        for item in data["jobs"]:
            yield {"url": item.get("url"), "title": item.get("jobTitle"), "company": item.get("companyName"),
                   "location": (item.get("jobGeo") or "") + " Remote",
                   "salary": None, "full_description": plain(item.get("jobDescription") or item.get("jobExcerpt")),
                   "description_is_excerpt": not bool(item.get("jobDescription")),
                   "site": provider, "listing_only": True, "posted_at": item.get("pubDate")}
    elif provider == "jobseveryhour":
        from urllib.parse import urlsplit
        for item in data["jobs"][:30]:
            url=item.get("url") or ""
            parsed=urlsplit(url)
            if parsed.scheme!="https" or parsed.hostname!="jobseveryhour.com" or parsed.username or parsed.password or parsed.port not in (443,None) or not parsed.path.startswith("/job/"):
                continue
            loc=item.get("location") or ""
            if item.get("remote") is True and "remote" not in loc.lower():
                loc+=" Remote"
            yield {"url":url,"title":item.get("title"),"location":loc.strip(),"salary":item.get("salary"),
                   "full_description":"","site":provider,"listing_only":True}
    elif provider == "usajobs":
        for item in data["SearchResult"]["SearchResultItems"]:
            row = item["MatchedObjectDescriptor"]
            detail = row.get("UserArea", {}).get("Details", {})
            loc = row.get("PositionLocationDisplay") or ""
            if detail.get("RemoteIndicator") is True:
                loc += " Remote"
            desc = "\n".join(str(x or "") for x in (row.get("QualificationSummary"),
                      detail.get("JobSummary"), detail.get("MajorDuties")))
            yield {"url": row.get("PositionURI"), "title": row.get("PositionTitle"), "company": row.get("OrganizationName"),
                   "location": loc, "salary": None, "full_description": plain(desc),
                   "site": provider, "listing_only": True, "posted_at": row.get("PublicationStartDate")}
    elif provider == "adzuna":
        for item in data["results"]:
            yield {"url": item.get("redirect_url"), "title": item.get("title"), "company": (item.get("company") or {}).get("display_name"),
                   "location": (item.get("location") or {}).get("display_name"),
                   # The API includes model-estimated salaries; never hard-filter by these.
                   "salary": None, "full_description": plain(item.get("description")),
                   "description_is_excerpt": True, "site": provider, "listing_only": True, "posted_at": item.get("created")}
    else:
        raise ValueError("Unknown board feed")


def permitted_jobspy(cfg):
    """A blanket opt-in is not source-specific permission."""
    records=cfg.get("jobgetter",{}).get("jobspy_permissions",{})
    if not isinstance(records,dict):
        return set()
    return {name for name,record in records.items() if name in JOBSPY
            and isinstance(record,dict) and isinstance(record.get("basis"),str)
            and len(record["basis"].strip())>=12
            and type(record.get("confirmed_at")) in (int,float)
            and record["confirmed_at"]>0}


def available_boards(cfg):
    opts = cfg.get("jobgetter", {})
    boards = set(PUBLIC)
    if opts.get("dice", True):
        boards.add("dice")
    if opts.get("public_job_feeds", True) is False:
        boards -= PUBLIC
    # Only configured JobSpy boards; explicit access acknowledgement required.
    if opts.get("jobspy", True) and opts.get("allow_jobspy", False):
        configured = cfg.get("boards", cfg.get("sites", ["indeed", "google"]))
        boards |= set(configured or []) & permitted_jobspy(cfg)
    if os.getenv("USAJOBS_API_KEY") and os.getenv("USAJOBS_EMAIL"):
        boards.add("usajobs")
    if os.getenv("ADZUNA_APP_ID") and os.getenv("ADZUNA_APP_KEY"):
        boards.add("adzuna")
    if opts.get("jobseveryhour",False):
        boards.add("jobseveryhour")
    disabled = set(opts.get("disabled_boards") or [])
    return boards - disabled


def fetch_board(client, provider, cfg, attempt):
    if provider == "dice":
        return dice(cfg, attempt)
    if provider in JOBSPY:
        raise ValueError("JobSpy uses separate adapter")
    headers = {"Accept": "application/json"}
    if provider == "remoteok":
        url, params = "https://remoteok.com/api", {}
    elif provider == "remotive":
        url, params = "https://remotive.com/api/remote-jobs", {"category": "software-dev"}
    elif provider == "jobicy":
        url, params = "https://jobicy.com/api/jobs", {"count": 100, "geo": "usa"}
    elif provider == "jobseveryhour":
        # Rotate documented skill feeds when relevant; one request per scheduled run.
        terms=" ".join(queries(cfg)).casefold()
        paths=["remote.json"]
        if "c#" in terms or "csharp" in terms:
            paths.append("skills/csharp.json")
        if ".net" in terms or "dotnet" in terms:
            paths.append("skills/dotnet.json")
        url,params="https://jobseveryhour.com/api/v1/"+paths[max(0,attempt-1)%len(paths)],{}
    elif provider == "usajobs":
        url = "https://data.usajobs.gov/api/Search"
        params = {"Keyword": query_slice(cfg, attempt, 1)[0], "ResultsPerPage": 50,
                  "DatePosted": 7}
        headers.update({"Authorization-Key": os.environ["USAJOBS_API_KEY"],
                        "User-Agent": os.environ["USAJOBS_EMAIL"]})
    elif provider == "adzuna":
        url = "https://api.adzuna.com/v1/api/jobs/us/search/1"
        params = {"app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"],
                  "what": query_slice(cfg, attempt, 1)[0], "results_per_page": 50, "max_days_old": 7}
    else:
        raise ValueError("No approved adapter")
    response = client.get(url, params=params, headers=headers)
    response.raise_for_status()
    return list(normalize_feed(provider, response.json()))
