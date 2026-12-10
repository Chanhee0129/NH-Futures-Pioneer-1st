"""Publish Team 10's allowlisted read model to its fixed public D1 identity."""
import hashlib,json
from datetime import datetime
from export_public import HERE,KST,export,canonical,read
from validate_public import validate_payload
from personal_sync import request,save


def upload(source=None):
    from publish import local_lock
    private=HERE/'private'
    config=read(private/'team_connection.json')
    if not config:raise ValueError('Team API publisher is not configured')
    with local_lock(private/'publish.lock') as acquired:
        if not acquired:return 'busy'
        payload=export(**({'source':source} if source else {}))
        validate_payload(payload)
        fingerprint=hashlib.sha256(canonical({k:v for k,v in payload.items() if k!='published_at'}).encode()).hexdigest()
        state=read(private/'team_sync_state.json',{})
        if state.get('fingerprint')==fingerprint:return 'unchanged'
        status,remote=request(config['server'],'sync-status',token=config['write_key'])
        if status!=200:raise RuntimeError('Team authorization unavailable: '+str(status))
        status,result=request(config['server'],'data','PUT',dict(payload=payload,revision=remote['revision']),config['write_key'])
        if status!=200:raise RuntimeError('Team upload pending: '+str(status))
        # A public HTTPS read must exactly match before marking synchronization done.
        status,public=request(config['server'],'team')
        if status!=200 or public.get('payload')!=payload:raise RuntimeError('Public D1 snapshot verification failed')
        save(private/'team_sync_state.json',dict(fingerprint=fingerprint,revision=result['revision'],synced_at=public['synced_at']))
        save(private/'last_sync_status.json',dict(ok=True,at=datetime.now(KST).isoformat(),result='d1_published_and_verified'))
        return 'published'
