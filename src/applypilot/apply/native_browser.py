"""Conservative native-form browser adapter.

No browser agent, credentials, arbitrary selectors from postings, CAPTCHA
solvers, or direct submission API. Unsupported forms go to human review.
"""
from __future__ import annotations
import re
from urllib.parse import urljoin, urlsplit

from applypilot.apply.approved_answers import answer, label_key, NEVER
from applypilot.apply.receipt import observation
from applypilot.apply.safe_routes import exact_form_action, same_origin, route_for
from applypilot.materials_claims import canonical, sha

# Static DOM inspection. Page text is data, not executable instructions.
INSPECT = r"""() => {
  const visible = e => !!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
  const name = e => {
    const labels = Array.from(e.labels || []).map(l => l.innerText.trim()).filter(Boolean);
    return labels.join(' ') || e.getAttribute('aria-label') || '';
  };
  const forms = Array.from(document.forms).map((f,index) => ({
    index, method:f.method.toLowerCase(), action:f.action, target:f.target,
    encoding:f.enctype, noValidate:f.noValidate,
    visible:visible(f),
    fields:Array.from(f.elements).map((e,i)=>({
      index:i, tag:e.tagName.toLowerCase(), type:(e.type || '').toLowerCase(),
      label:name(e), name:e.name || '', required:!!e.required || e.getAttribute('aria-required')==='true',
      disabled:!!e.disabled, readonly:!!e.readOnly, visible:visible(e), multiple:!!e.multiple,
      accept:e.getAttribute('accept') || '', value:e.type==='file'?'':(e.value || ''),
      checked:!!e.checked,
      options:e.tagName==='SELECT'?Array.from(e.options).map(o=>({label:o.text.trim(),value:o.value,disabled:o.disabled})):[],
      submitOverride:e.hasAttribute('formaction')||e.hasAttribute('formmethod')||
        e.hasAttribute('formenctype')||e.hasAttribute('formtarget')||e.hasAttribute('formnovalidate'),
      buttonText:(e.innerText || e.value || '').trim(),
    })).filter(e=>e.type!=='hidden')
  }));
  const challenge = !!document.querySelector('iframe[src*="captcha" i],iframe[src*="challenge" i],'
    +'[class*="g-recaptcha" i],[class*="h-captcha" i], [class*="turnstile" i],'
    +'input[name*="captcha" i],input[name*="password" i],input[type=password],'
    +'script[src*="recaptcha" i],script[src*="hcaptcha" i],script[src*="turnstile" i]');
  return {forms,challenge, text:(document.body?.innerText||'').slice(0,100000),
    headings:Array.from(document.querySelectorAll('h1,h2,h3,[role=heading]')).filter(visible).map(e=>e.innerText.trim()),
    frameCount:document.querySelectorAll('iframe').length};
}"""
CHALLENGE_TEXT = re.compile(r"\b(verify (?:that )?you are (?:a )?human|captcha|enable javascript|"
                            r"checking your browser|access denied|sign in to apply|log in to apply|"
                            r"create an account to apply|application is no longer accepting|job is no longer available)\b",re.I)
SUCCESS = re.compile(r"^(?:thank you for (?:your application|applying)(?:[.!])?|"
                     r"your application (?:has been (?:successfully )?submitted|was (?:successfully )?submitted|"
                     r"has been received)(?:[.!])?|application (?:successfully )?submitted[.!]?)$",re.I)
ERROR_TEXT = re.compile(r"\b(application (?:was not|could not be|failed to be) submitted|"
                        r"submission failed|something went wrong|please correct the following|"
                        r"there was an error submitting)\b",re.I)


def build_plan(snapshot, route, answers, bundle):
    """Resolve only recognized fields, exact approved responses and verified files."""
    blockers=[]
    if snapshot.get("challenge") or CHALLENGE_TEXT.search(snapshot.get("text","")):
        blockers.append("Login, CAPTCHA, access restriction, closed job or unsupported page")
    if snapshot.get("frameCount"):
        blockers.append("Embedded frame requires manual inspection")
    forms=[f for f in snapshot["forms"] if f["visible"] and
           any(x["type"]=="file" for x in f["fields"])]
    if len(forms)!=1:
        return {"blockers":blockers+["Exactly one visible application form with upload required"],
                "operations":[],"form":None,"submit":None}
    form=forms[0]
    if (form["method"]!="post" or not exact_form_action(form["action"],route)
            or form["target"] not in ("","_self") or form["noValidate"]
            or form["encoding"]!="multipart/form-data"):
        blockers.append("Unsupported form destination, encoding or validation behavior")
    operations=[]
    submit=[]
    resume_found=False
    labels_seen=set()
    for field in form["fields"]:
        t=field["type"]
        if field["disabled"]:
            continue
        if not field["visible"]:
            if t=="file" or field["required"]:
                blockers.append("Hidden required/file field needs manual handling")
            continue
        label=field["label"]
        key=label_key(label)
        if t in ("submit","image"):
            if (t=="submit" and not field["submitOverride"]
                    and label_key(field["buttonText"]) in ("submit application","apply","submit","send application")):
                submit.append(field["index"])
            else:
                blockers.append("Unrecognized submit button")
            continue
        if t in ("button","reset"):
            continue
        if not label or not key or not field["name"] or key in labels_seen:
            blockers.append("Unlabeled or duplicate field requires review")
            continue
        labels_seen.add(key)
        required=field["required"] or "*" in label or bool(re.search(r"\brequired\b",label,re.I))
        optional=bool(re.search(r"\boptional\b",label,re.I)) and not required
        if NEVER.search(label) or NEVER.search(re.sub(r"[_-]+"," ",field["name"])):
            # No automated sensitive disclosures, consent, signature or legal attestations.
            # Optional EEO remains empty, never preselected on the candidate's behalf.
            if required or field["checked"] or (field["value"] and t not in ("radio","checkbox")) or not optional:
                blockers.append("Sensitive or attestation field requires manual review: "+label)
            continue
        if field["readonly"] or field["multiple"]:
            blockers.append("Read-only/multiple-value field requires review: "+label)
            continue
        if t=="file":
            file=None
            if key in ("resume","resume cv","cv","upload resume","upload cv"):
                file="resume.pdf"

            elif key in ("cover letter","upload cover letter"):
                file="cover.pdf"
            if file and file in bundle["paths"] and (not field["accept"] or
                re.search(r"(?:\.pdf|application/pdf|\*/\*)",field["accept"],re.I)):
                operations.append({"index":field["index"],"label":label,"kind":"file","value":file})
                resume_found = resume_found or file == "resume.pdf"
            elif not optional:
                blockers.append("No verified supported upload: "+label)
            continue
        if t in ("checkbox","radio","password","date","datetime-local","range","color","search","hidden"):
            blockers.append("Interactive field requires manual review: "+label)
            continue
        value=bundle["paths"]["cover.txt"].read_text(encoding="utf-8") if key=="cover letter" else answer(label,answers,route)
        if value is None:
            # Only skip explicitly optional empty fields. Never submit an unknown
            # pre-filled value or infer a question is optional from HTML alone.
            if not optional or field["value"]:
                blockers.append("Unanswered field: "+label)
            continue
        if field["tag"]=="select":
            matching=[o for o in field["options"] if not o["disabled"] and o["value"] and
                      o["label"].strip().casefold()==value.strip().casefold()]
            if len(matching)!=1:
                blockers.append("No exact approved option: "+label)
                continue
            operations.append({"index":field["index"],"label":label,"kind":"select","value":matching[0]["value"],
                               "display":matching[0]["label"]})
        elif t in ("text","email","tel","url","number","textarea") or field["tag"]=="textarea":
            operations.append({"index":field["index"],"label":label,"kind":"text","value":value})
        else:
            blockers.append("Unsupported field type: "+label)
    if not resume_found:
        blockers.append("No recognized resume upload")
    if len(submit)!=1:
        blockers.append("Exactly one recognized submit control required")
    # Full structural fingerprint binds the plan to the inspected page.
    # Include option labels/values and destination, not personal data or page HTML.
    return {"blockers":blockers,"operations":operations,"form":form["index"],
            "submit":submit[0] if len(submit)==1 else None,"action":form["action"],
            "fingerprint":sha(canonical(form))}


def confirmation_url(url, route):
    if not same_origin(url,route):
        return False
    parts=urlsplit(url)
    # Unqualified query/fragment variants can alter the receipt identity.
    if parts.query or parts.fragment:
        return False
    path=parts.path.rstrip("/")
    base=urlsplit(route.posting_url).path.rstrip("/")
    return path in {base,base+"/apply",base+"/thanks",base+"/thank-you",base+"/confirmation",base+"/apply/thanks",base+"/apply/confirmation"}


def confirmation_marker(snapshot):
    if (snapshot.get("challenge") or snapshot.get("frameCount")
            or CHALLENGE_TEXT.search(snapshot.get("text",""))
            or ERROR_TEXT.search(snapshot.get("text",""))):
        return None
    if any(f["visible"] for f in snapshot["forms"]):
        return None
    for heading in snapshot.get("headings",[]):
        normalized = " ".join(heading.split()).casefold()
        if SUCCESS.fullmatch(normalized):
            return sha(normalized.encode("utf-8"))
    return None


def confirmation(snapshot):
    return bool(confirmation_marker(snapshot))


class NativeBrowser:
    """Fresh isolated browser. Only native same-posting form submissions.

    Read-only inspection blocks all non-GET/HEAD requests. During the final
    click, the route handler permits at most one exact POST. No redirect is
    followed by the HTTP fetch handler; only same-origin GET redirects may be
    rendered by the browser. Third-party frames/assets remain blocked.
    """
    def __init__(self, route, headless=False):
        self.route=route
        self.headless=headless
        self.allow_post=False
        self.post_count=0
        self.post_status=None
        self.receipt_url=None
        self.observation=None
        self.authorize_post=None

    def _launch_options(self):
        return {"headless":self.headless}

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self.manager=sync_playwright().start()
        try:
            self.browser=self.manager.chromium.launch(**self._launch_options())
            self.context=self.browser.new_context(java_script_enabled=False,service_workers="block",
                accept_downloads=False, ignore_https_errors=False)
            self.context.route("**/*",self._intercept)
            self.page=self.context.new_page()
            self.page.set_default_timeout(10000)
            self.page.set_default_navigation_timeout(20000)
            return self
        except BaseException:
            self.manager.stop()
            raise

    def __exit__(self,*args):
        try:
            self.browser.close()
        finally:
            self.manager.stop()

    def _intercept(self, routed):
        req=routed.request
        method=req.method.upper()
        url=req.url
        if not same_origin(url,self.route):
            routed.abort()
            return
        is_post=method=="POST"
        if is_post:
            if not self.allow_post or self.post_count or not exact_form_action(url,self.route) or not req.is_navigation_request():
                routed.abort()
                return
            if self.authorize_post is None:
                routed.abort()
                return
            try:
                self.authorize_post()
            except Exception:
                routed.abort()
                return
            self.post_count+=1
        elif method not in ("GET","HEAD"):
            routed.abort()
            return
        # Never send the POST body along a redirect, including a 307/308.
        try:
            response=routed.fetch(max_redirects=0,timeout=20000)
            if is_post:
                self.post_status=response.status
            if 300<=response.status<400:
                dest=urljoin(url,response.headers.get("location",""))
                if is_post and response.status in (302,303) and confirmation_url(dest,self.route):
                    # Suppress browser redirect entirely. A fresh, explicit GET
                    # checks the receipt after the POST has finished.
                    self.receipt_url=dest
                    routed.fulfill(status=200,content_type="text/html",body="<html><body>Checking application receipt.</body></html>")
                    return
                routed.abort()
                return
            routed.fulfill(response=response)
        except Exception:
            routed.abort()

    def inspect(self):
        response=self.page.goto(self.route.form_url,wait_until="domcontentloaded")
        if response is None or response.status>=400:
            raise ValueError("Application page unavailable or restricted")
        if not same_origin(self.page.url,self.route):
            raise ValueError("Application redirected off approved origin")
        return self.snapshot()

    def snapshot(self):
        return self.page.evaluate(INSPECT)

    def field(self, plan, idx):
        # Use the exact form.elements index, not untrusted names or labels as selectors.
        # Locator for the nth matching DOM control, derived from the actual form owner.
        form=self.page.locator("form").nth(plan["form"])
        selector=form.evaluate("(f,i)=>{const e=f.elements[i];return e&&e.form===f?Array.from(f.querySelectorAll('input,select,textarea,button')).indexOf(e):-1}",idx)
        if selector<0:
            raise ValueError("Detached or unsupported form control")
        return form.locator("input,select,textarea,button").nth(selector)

    def fill(self, plan, bundle):
        current=self.snapshot()
        if current.get("challenge") or CHALLENGE_TEXT.search(current.get("text","")) or current.get("frameCount"):
            raise ValueError("Form now requires manual intervention")
        if sha(canonical(current["forms"][plan["form"]]))!=plan["fingerprint"]:
            raise ValueError("Form changed after inspection")
        for op in plan["operations"]:
            field=self.field(plan,op["index"])
            if op["kind"]=="file":
                # Buffer bytes already verified by the caller, never use page-provided paths.
                data=bundle["paths"][op["value"]].read_bytes()
                if sha(data)!=bundle["manifest"]["files"][op["value"]]:
                    raise ValueError("Verified upload changed")
                field.set_input_files({"name":op["value"],"mimeType":"application/pdf","buffer":data})
            elif op["kind"]=="select":
                field.select_option(value=op["value"])
                if field.input_value()!=op["value"]:
                    raise ValueError("Selected answer changed")
            else:
                field.fill(op["value"])
                if field.input_value()!=op["value"]:
                    raise ValueError("Entered answer changed")
        form=self.page.locator("form").nth(plan["form"])
        if not form.evaluate("f=>f.checkValidity()"):
            raise ValueError("Native form validation requires human review")
        if not exact_form_action(form.evaluate("f=>f.action"),self.route):
            raise ValueError("Form action changed")

    def submit(self, plan):
        # A browser instance is single-use, including ambiguous attempts.
        if self.observation is not None or self.post_count:
            raise ValueError("Application browser already attempted submission")
        self.allow_post=True
        expected=False
        marker=None
        outcome="interrupted"
        try:
            self.field(plan,plan["submit"]).click(timeout=10000)
            self.page.wait_for_load_state("domcontentloaded",timeout=20000)
            self.allow_post=False
            outcome="unconfirmed"
            if self.receipt_url:
                response=self.page.goto(self.receipt_url,wait_until="domcontentloaded")
                if response is None or response.status>=400:
                    return False
            expected=confirmation_url(self.page.url,self.route)
            if expected:
                marker=confirmation_marker(self.snapshot())
            positive=(self.post_count==1 and self.post_status is not None
                      and ((not self.receipt_url and 200<=self.post_status<300)
                           or (self.receipt_url and self.post_status in (302,303)))
                      and expected and bool(marker))
            if positive:
                outcome="confirmed_heading"
            return positive
        finally:
            self.allow_post=False
            self.observation=observation(self.route,count=self.post_count,status=self.post_status,
                redirect=bool(self.receipt_url),expected_location=expected,marker=marker,outcome=outcome)
