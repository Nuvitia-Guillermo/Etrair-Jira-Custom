"""Project pilot widget behind the deployment's page-authorized reverse proxy."""
import hmac
from html import escape
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from pilot import run, use_windows_trust_store


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Jira synchronization</title>
<style>body{font:16px system-ui;color:#183541;max-width:48rem;padding:1rem}
button{background:#145a70;color:white;border:0;border-radius:.3rem;padding:.7rem 1.4rem}
li{margin:.4rem 0}button:disabled{opacity:.6}</style>
<h2>Jira synchronization</h2><p>TEST pilot · ISSUE</p><button id="run">Run now</button>
<section aria-live="polite"><p id="status"></p><ul id="details"></ul></section>
<script>
const button=document.getElementById('run'), statusLine=document.getElementById('status');
const details=document.getElementById('details');
button.onclick=async()=>{
  button.disabled=true; statusLine.textContent='Sync in progress…'; details.replaceChildren();
  try {
    const response=await fetch('run',{method:'POST',headers:{'X-Pilot-Action':'run'}});
    const result=await response.json();
    statusLine.textContent=result.error || ('Run '+result.run_id+(result.warnings.length?' completed with warnings':' completed'));
    for (const entry of [...(result.changes||[]), ...(result.warnings||[])]) {
      const row=document.createElement('li'); row.textContent=entry; details.append(row);
    }
  } catch { statusLine.textContent='Run status unavailable. Check the service history.'; }
  finally {button.disabled=false;}
};
</script></html>"""


def app(env, start_response):
    def respond(status, content, mime="application/json"):
        start_response(status, [("Content-Type", mime), ("Cache-Control", "no-store")])
        return [content.encode("utf-8")]

    secret = os.environ.get("ETRAIR_GATEWAY_SECRET", "")
    if not secret or not hmac.compare_digest(env.get("HTTP_X_ETRAIR_GATEWAY", ""), secret):
        return respond("403 Forbidden", '{"error":"Page access required"}')
    config = os.environ["ETRAIR_PILOT_CONFIG"]
    path = env["PATH_INFO"]
    if path == "/" and env["REQUEST_METHOD"] == "GET":
        issue = json.loads(Path(config).read_text(encoding="utf-8-sig"))["issue"]
        return respond("200 OK", PAGE.replace("ISSUE", escape(issue)), "text/html; charset=utf-8")
    if path == "/run" and env["REQUEST_METHOD"] == "POST":
        if env.get("HTTP_ORIGIN") != os.environ["ETRAIR_WIDGET_ORIGIN"] or env.get("HTTP_X_PILOT_ACTION") != "run":
            return respond("403 Forbidden", '{"error":"Invalid run request"}')
        try:
            result = run(config)
        except Exception:
            return respond("503 Service Unavailable", '{"error":"Could not start run. Check the service configuration or active run."}')
        return respond("200 OK", json.dumps(result))
    return respond("404 Not Found", '{"error":"Unknown action"}')


if __name__ == "__main__":
    from waitress import serve
    use_windows_trust_store()
    origin = urlsplit(os.environ["ETRAIR_WIDGET_ORIGIN"])
    if origin.scheme != "https" or not origin.hostname or not os.environ["ETRAIR_GATEWAY_SECRET"]:
        raise ValueError("Configure the HTTPS widget origin and gateway credential")
    serve(app, host="127.0.0.1", port=int(os.environ.get("ETRAIR_PILOT_PORT", "8091")))
