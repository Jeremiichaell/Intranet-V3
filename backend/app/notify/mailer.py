"""STUB LOCAL (no se instala)."""
import requests
def parse_recipients(s):
    out=[]
    for x in str(s or "").replace(";",",").split(","):
        x=x.strip().lower()
        if "@" in x and x not in out: out.append(x)
    return out
def notify_recipients(): return ["ramses.sanchez@grupocsi.com","jeremy.resendiz@grupocsi.com"]
def send(to, subject, text, html=None): return True, "stub"
