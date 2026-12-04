import base64, json, subprocess, sys, tempfile, time, urllib.request, urllib.parse, os
GAMES = os.environ.get("GAMES_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KEY = os.environ.get("PLAY_SA_KEY", os.path.join(GAMES, "play-service-account.json"))
PKG = os.environ.get("PLAY_PACKAGE", "com.example.mygame")
d=json.load(open(KEY))
b64=lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
now=int(time.time())
h=b64(json.dumps({"alg":"RS256","typ":"JWT"}).encode())
p=b64(json.dumps({"iss":d["client_email"],"scope":"https://www.googleapis.com/auth/androidpublisher","aud":d["token_uri"],"iat":now,"exp":now+3600}).encode())
with tempfile.NamedTemporaryFile("w",delete=False) as f: f.write(d["private_key"]); kp=f.name
try:
    sig=subprocess.run(["openssl","dgst","-sha256","-sign",kp],input=f"{h}.{p}".encode(),capture_output=True,check=True).stdout
finally: os.unlink(kp)
body=urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:jwt-bearer","assertion":f"{h}.{p}.{b64(sig)}"}).encode()
tok=json.load(urllib.request.urlopen(d["token_uri"],body))["access_token"]
def get(u):
    try: return urllib.request.urlopen(urllib.request.Request(u,headers={"Authorization":"Bearer "+tok})).status
    except urllib.error.HTTPError as e: return f"{e.code} {e.read().decode()[:200]}"
print("token ok")
print("onetimeproducts:", get(f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{PKG}/oneTimeProducts"))
