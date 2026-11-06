"""Bounded retries for public reads only, no redirects and no credential logging."""
import json
import time
from urllib import request, error, parse

class ReadError(RuntimeError):
    pass

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReadError("redirect_blocked")

class PublicHTTP:
    HOSTS={"gamma-api.polymarket.com","clob.polymarket.com"}
    def __init__(self,*,opener=None,sleep=time.sleep,clock=time.monotonic):
        self.opener=opener or request.build_opener(NoRedirect())
        self.sleep,self.clock=sleep,clock
        self.last=None

    def get(self,url):
        target=parse.urlparse(url)
        if target.scheme!="https" or target.hostname not in self.HOSTS or target.username:
            raise ReadError("public_read_host_not_allowed")
        for attempt in range(3):
            if self.last is not None:
                self.sleep(max(0,.25-(self.clock()-self.last))) # <=4 requests/sec
            self.last=self.clock()
            try:
                req=request.Request(url,headers={"User-Agent":"EIST-research-readonly/1.0"})
                with self.opener.open(req,timeout=10) as response:
                    return json.load(response)
            except error.HTTPError as exc:
                if exc.code not in (429,500,502,503,504) or attempt==2:
                    raise ReadError("public_http_"+str(exc.code)+':'+target.hostname+target.path) from None
                wait=exc.headers.get("Retry-After","")
                self.sleep(min(10,float(wait)) if wait.isdigit() else 2**attempt)
            except (error.URLError,TimeoutError,OSError):
                if attempt==2:
                    raise ReadError("public_read_connection_failed") from None
                self.sleep(2**attempt)
            except (ValueError,TypeError):
                raise ReadError("invalid_json_response") from None
