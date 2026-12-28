import json, os, urllib.error, urllib.parse, urllib.request
T = os.environ["IG_TOKEN"]
def get(p, **q):
    try:
        return json.load(urllib.request.urlopen("https://graph.facebook.com/v25.0/" + p + "?" + urllib.parse.urlencode({**q, "access_token": T}), timeout=60))
    except urllib.error.HTTPError as e:
        return {"error": json.loads(e.read()).get("error", {}).get("message", "")[:200]}
me = get("me", fields="id,name,username")
print("CHECK me", me)
print("CHECK page", get("me", fields="link,instagram_business_account{username},is_published"))
d = get("debug_token", input_token=T).get("data", {})
print("CHECK token", {k: d.get(k) for k in ("type", "is_valid", "expires_at", "data_access_expires_at", "scopes", "granular_scopes")})
