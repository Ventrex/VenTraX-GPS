"""Optional Web Push transport. Receives no coordinates; endpoints are private."""
import base64
import json
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

ALLOWED_HOSTS = ('fcm.googleapis.com', 'updates.push.services.mozilla.com',
                 'push.apple.com', 'notify.windows.com')

def settings():
    return (os.environ.get('VAPID_PUBLIC_KEY',''), os.environ.get('VAPID_PRIVATE_KEY',''),
            os.environ.get('VAPID_SUBJECT',''))

def enabled():
    return all(settings())

def valid_subscription(data):
    if not isinstance(data, dict):
        return False
    endpoint=data.get('endpoint')
    keys=data.get('keys')
    if not isinstance(endpoint,str) or len(endpoint)>2048 or not isinstance(keys,dict):
        return False
    try:
        url=urlsplit(endpoint)
        host=url.hostname or ''
        if (url.scheme!='https' or url.username or url.password or url.port not in (None,443)
                or url.fragment or not any(host==h or host.endswith('.'+h) for h in ALLOWED_HOSTS)):
            return False
        for key,length in (('p256dh',65),('auth',16)):
            value=keys.get(key)
            if not isinstance(value,str) or len(value)>150:
                return False
            if len(base64.urlsafe_b64decode(value+'='*(-len(value)%4)))!=length:
                return False
        return True
    except (ValueError,TypeError):
        return False

def send(subscription, title, body, code, tag):
    """Transport isolated from gameplay. Do not follow redirects to arbitrary hosts."""
    if not enabled() or not valid_subscription(subscription):
        return False
    from pywebpush import webpush, WebPushException
    import requests
    class NoRedirectSession(requests.Session):
        def request(self,*args,**kwargs):
            kwargs['allow_redirects']=False
            return super().request(*args,**kwargs)
    _,private,subject=settings()
    try:
        with NoRedirectSession() as session:
            webpush(subscription_info=subscription, data=json.dumps({
                'title':title,'body':body,'code':code,'tag':tag}),
                vapid_private_key=private,vapid_claims={'sub':subject},
                ttl=45,timeout=5,requests_session=session)
        return True
    except (WebPushException, requests.RequestException, ValueError):
        return False


# Blocking HTTPS must not stall gevent's game loop. Worker threads never access Flask/SQLite.
_pool=ThreadPoolExecutor(max_workers=4, thread_name_prefix='vxpush')
def enqueue(subscription,title,body,code,tag):
    return _pool.submit(send,subscription,title,body,code,tag)
