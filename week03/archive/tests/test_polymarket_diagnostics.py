from io import BytesIO
from urllib.error import HTTPError
from email.message import Message
from week03.src.data.diagnostics import diagnose
from week03.src.data.http import PublicHTTP, ReadError
import pytest


class Response(BytesIO):
    def __init__(self, body, status=200, **headers):
        super().__init__(body)
        self.status=status
        self.headers=headers


def test_451_1026_is_legal_category_without_claiming_country_or_retry():
    class Opener:
        def __init__(self): self.calls=[]
        def open(self, req, timeout):
            self.calls.append(req.full_url)
            if 'gamma-api' in req.full_url:
                return Response(b'[]')
            return Response(b'error code: 1026\n',status=451,Server='cloudflare')
    opener=Opener(); result=diagnose(opener)
    assert result['classification']=='CLOUDFLARE_LEGAL_RESTRICTION'
    assert result['specific_jurisdiction_and_legal_basis']=='NOT_VERIFIED'
    assert len(opener.calls)==3 and not result['automatic_retry_451']


def test_geoblock_ip_is_not_saved_in_diagnostic():
    class Opener:
        def open(self, req, timeout):
            return Response(b'{"blocked":true,"country":"US","region":"NY","ip":"192.0.2.55"}')
    result=diagnose(Opener())
    assert '192.0.2.55' not in str(result)


def test_production_http_does_not_retry_451():
    class Opener:
        calls=0
        def open(self,req,timeout):
            self.calls+=1
            raise HTTPError(req.full_url,451,'legal',Message(),BytesIO(b'error code: 1026'))
    opener=Opener()
    with pytest.raises(ReadError,match='451'):
        PublicHTTP(opener=opener,sleep=lambda _:pytest.fail('451 must not retry')).get('https://clob.polymarket.com/book?token_id=fixture')
    assert opener.calls==1
