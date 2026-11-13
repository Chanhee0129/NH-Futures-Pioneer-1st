"""python -m week04.trading.llm_decision --help"""
import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from .decision_logger import DATA_ROOT, DecisionLogger, instant, utcnow
from .decision_schema import QuantCandidate, EvidenceSnapshot, wire
from .evidence_builder import EvidenceBuilder
from .llm_decision_engine import DecisionEngine
from .mock_candidate import mock_candidate, MockProvider, MockQuantAdapter
from .providers import ConfiguredProvider
from .integration import DecisionBridge


def main():
    parser = argparse.ArgumentParser(description='Quant-first company/index decision engine; no live orders')
    parser.add_argument('command', choices=['mock', 'evaluate', 'collect', 'discover', 'discover-evidence', 'shadow-probe', 'schema'], nargs='?', default='mock')
    parser.add_argument('--mode', choices=['MOCK', 'SHADOW', 'MOCK_TRADE'], default='MOCK')
    parser.add_argument('--provider', choices=['mock', 'configured'], default='mock')
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--snapshot-output', type=Path, help='Publish the collected company evidence snapshot')
    parser.add_argument('--knowledge-cutoff', help='Timezone-aware pre-event baseline timestamp for a published snapshot')
    parser.add_argument('--env-file', type=Path, help='LLM environment file, default week04/.env')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--asset', choices=['SAMSUNG_ELECTRONICS', 'SK_HYNIX', 'NAVER'], default='SAMSUNG_ELECTRONICS',
                        help='Company for source discovery; old synthetic mock remains NAVER')
    parser.add_argument('--nh-readonly', action='store_true')
    parser.add_argument('--trade-date', type=date.fromisoformat)
    parser.add_argument('--scenario', choices=['no-news', 'positive-guidance', 'required-missing'], default='no-news')
    args = parser.parse_args()
    if args.command in {'discover', 'shadow-probe'}:
        parser.error('Legacy NH backend is not included. Use Opportunity Engine/run.py check-api or live for market data.')
    if args.command == 'schema':
        print(json.dumps({'candidate': QuantCandidate.model_json_schema(),
            'evidence_snapshot': EvidenceSnapshot.model_json_schema()}, ensure_ascii=False, indent=2))
        return 0
    # Deterministic MOCK uses a labeled simulated trading clock. Configured LLM
    # still uses elapsed wall time, so a slow response cannot bypass expiration.
    saved_candidate = None
    if args.command == 'mock':
        template = args.candidate or Path(__file__).with_name('examples') / 'mock_candidate.json'
        saved_candidate = QuantCandidate.model_validate_json(template.read_text(encoding='utf-8-sig'))
    base = saved_candidate.signal_time if saved_candidate else mock_candidate().signal_time
    started = datetime.now(timezone.utc)
    clock = (lambda: (base + (datetime.now(timezone.utc)-started)).isoformat()) if args.command == 'mock' else utcnow
    root = args.root or DATA_ROOT / ('mock' if args.command == 'mock' else 'shadow')
    if args.root is None and args.command == 'mock':
        root = root / started.strftime('%Y%m%dT%H%M%S%f')
    logger = DecisionLogger(root, clock=clock)
    try:
        if args.command == 'shadow-probe':
            if args.trade_date is None:
                parser.error('shadow-probe requires --trade-date YYYY-MM-DD')
            from .nh_adapter import shadow_probe
            report = shadow_probe(logger, args.trade_date)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'discover-evidence':
            from .sources import discover_company_earnings
            report = discover_company_earnings(logger, asset_id=args.asset)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(report['status'] != 'OK')
        if args.command == 'discover':
            from .nh_adapter import discover_contracts, NHMarketAdapter
            rows = discover_contracts(logger)
            report = {'contract_rows': rows, 'order_authority': False}
            if args.nh_readonly:
                adapter = NHMarketAdapter(logger)
                adapter.connect()
                report['nh_readonly'] = adapter.inspect(rows)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'collect':
            if not args.manifest:
                parser.error('collect requires --manifest')
            if args.snapshot_output and not args.knowledge_cutoff:
                parser.error('--snapshot-output requires --knowledge-cutoff')
            builder = EvidenceBuilder(logger)
            specs = json.loads(args.manifest.read_text(encoding='utf-8-sig'))
            if not isinstance(specs, list) or not specs:
                raise ValueError('Evidence manifest must be a nonempty list of configured sources')
            if any(spec.get('asset_id', args.asset) != args.asset for spec in specs):
                raise ValueError('Manifest company conflicts with --asset')
            specs = [{**spec, 'asset_id': args.asset} for spec in specs]
            report = [wire(builder.collect(spec)) for spec in specs]
            if args.snapshot_output:
                from .sources import publish_snapshot
                missing = [r['event_id'] for r in report if r['required'] and r['status'] in
                           {'DOWNLOAD_FAILED', 'PARSE_FAILED'}]
                snapshot = builder.snapshot(clock(), args.knowledge_cutoff, asset_id=args.asset,
                    coverage='INCOMPLETE' if missing else 'COMPLETE', missing_sources=missing)
                publish_snapshot(snapshot, args.snapshot_output)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(any(r['required'] and r['status'] != 'REVIEWED' for r in report))
        if args.command == 'mock':
            if args.mode != 'MOCK':
                parser.error('mock command is strictly MOCK; real SHADOW needs --candidate and --evidence')
            c = saved_candidate.model_copy(update={'candidate_id': 'mock_' + started.strftime('%Y%m%dT%H%M%S%f')})
            builder = EvidenceBuilder(logger)
            builder.market(c.market, synthetic=True)
            fixture_conflict = None
            if args.scenario == 'positive-guidance':
                from datetime import timedelta
                fact = ('SYNTHETIC TEST ONLY: NAVER has just officially raised recurring operating profit guidance '
                        'by 50% after signing a binding major new contract. This is new firm-specific information '
                        'relative to the pre-event spread baseline, effective immediately, not a real 2026 earnings fact.')
                evidence = builder.ingest(event_id='synthetic-guidance-up', source='SYNTHETIC IR',
                    document_type='EARNINGS', published_at=c.signal_time-timedelta(minutes=1),
                    source_reference='fixture://synthetic-guidance-up', text=fact, relevant_facts=[fact],
                    verified=True, verification_reference='fixture://synthetic-review', synthetic=True)
                builder.event(event_id=evidence.event_id, expected_at=evidence.published_at, required=True,
                    status='REVIEWED', evidence_ids=[evidence.evidence_id], source_reference='fixture://calendar')
                fixture_conflict = {'reason_code': 'MATERIAL_GUIDANCE_CHANGE', 'citations': [
                    {'evidence_id': evidence.evidence_id, 'quote': fact}], 'naver_relative_value_effect': 'UP',
                    'material': True, 'direct_conflict': True, 'economic_mechanism': 'Synthetic profit upgrade conflicts with short NAVER convergence.',
                    'horizon_start': evidence.published_at.isoformat(),
                    'horizon_end': (c.signal_time+timedelta(hours=1)).isoformat(),
                    'horizon_rationale': 'Synthetic immediate announcement overlaps the ten-minute hold.',
                    'priced_in_assessment': 'NOT_ESTABLISHED', 'market_evidence_ids': []}
            elif args.scenario == 'required-missing':
                builder.event(event_id='synthetic-missing-release', expected_at=c.signal_time, required=True,
                    status='RELEASED_MISSING', source_reference='fixture://calendar')
            snapshot = builder.snapshot(clock(), c.knowledge_cutoff)
        else:
            if not args.candidate or not args.evidence:
                parser.error('evaluate requires --candidate and --evidence')
            c = QuantCandidate.model_validate_json(args.candidate.read_text(encoding='utf-8-sig'))
            snapshot = EvidenceSnapshot.model_validate_json(args.evidence.read_text(encoding='utf-8-sig'))
        from .environment import llm_settings
        provider = (MockProvider(action='VETO', contradiction=fixture_conflict) if args.command == 'mock' and fixture_conflict
                    else MockProvider()) if args.provider == 'mock' else ConfiguredProvider(logger, config=llm_settings(args.env_file))
        engine = DecisionEngine(provider, logger, mode=args.mode)
        if args.command == 'mock':
            report = DecisionBridge(engine, MockQuantAdapter(lambda: instant(clock()))).on_candidate(c, snapshot)
        else:
            report = {'evaluation': wire(engine.evaluate(c, snapshot)), 'dispatch': 'NO_EXECUTOR_CONFIGURED'}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(report['evaluation']['status'] in {'ERROR', 'EXPIRED'})
    except Exception as exc:
        # Do not print validation input/HTTP exception text which might contain secrets.
        logger.write('cli_error', {'error_type': type(exc).__name__})
        print(json.dumps({'status': 'ERROR', 'error_type': type(exc).__name__, 'order_authority': False}))
        return 1
    finally:
        logger.close()


if __name__ == '__main__':
    raise SystemExit(main())
