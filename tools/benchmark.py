"""Run the live research benchmarks and save a report for each. This spends real search credits.

python tools/benchmark.py                 show the plan and the most credits it can use
python tools/benchmark.py --spend 1000    run every benchmark, never using more than 1,000 credits together
python tools/benchmark.py --spend 100 dubai
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

PLANS = {
    'global': dict(regions=['Global'], industry='General Business', mode='advanced'),
    'india': dict(regions=['India'], industry='General Business', mode='advanced'),
    'dubai': dict(regions=['Dubai, United Arab Emirates'], industry='Retail', mode='deep'),
    'guest': dict(regions=['Global'], industry='Marketing', submission_type='Guest Posting', mode='deep'),
    'usa': dict(regions=['USA'], industry='Manufacturing', research_category='manufacturing', mode='advanced'),
    'houston': dict(regions=['Houston, Texas, USA'], industry='Manufacturing', research_category='suppliers', mode='deep'),
    'hyderabad': dict(regions=['Hyderabad, Telangana, India'], industry='General Business', research_category='citations', mode='deep'),
}


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('names', nargs='*', help=', '.join(PLANS))
    parser.add_argument('--spend', type=int, default=0, help='the most search credits all runs may use together')
    parser.add_argument('--folder', default=str(ROOT / 'reports'))
    options = parser.parse_args()
    if unknown := set(options.names) - set(PLANS):
        parser.error(f'Unknown benchmark: {", ".join(sorted(unknown))}')
    from listingfinder import server
    from listingfinder.search_provider import keyed_providers
    from listingfinder.settings import MODES
    chosen = {name: PLANS[name] for name in options.names or PLANS}
    most = sum(MODES[plan['mode']].requests for plan in chosen.values())
    provider = next(iter(keyed_providers()), None)
    print(f"{len(chosen)} benchmarks, at most {most} search credits. Provider: {provider.name if provider else 'free search, no key set'}.")
    if not options.spend:
        return print('Nothing was run. Add --spend with the most credits you allow.')
    folder, left, client = Path(options.folder), options.spend, server.app.test_client()
    folder.mkdir(exist_ok=True)
    for name, plan in chosen.items():
        mode = MODES[plan['mode']]
        if left < 1:
            print(f'{name}: skipped, the credit limit is used up.')
            continue
        limits = mode.as_dict() | {'requests': min(mode.requests, left)}
        response = client.post('/search?stream=1', json=plan | {'mode': 'custom', 'custom': limits})
        if response.status_code != 200:
            print(f'{name}: {response.json}')
            continue
        done = None
        for line in response.response:
            event = json.loads(line)
            done = event if event.get('stage') in ('complete', 'failed') else done
        if not done or done['stage'] == 'failed':
            print(f"{name}: failed. {(done or {}).get('error', '')}")
            break
        left -= done['provider_calls']
        (folder / f'benchmark-{name}.json').write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding='utf-8')
        report = client.post(f"/runs/{done['run_id']}/report", json={'view': 'complete', 'format': 'xlsx'})
        if report.status_code == 200:
            (folder / f'benchmark-{name}.xlsx').write_bytes(report.data)
        calls = done['provider_calls']
        print(f"{name}: {done['message']} Credits {calls}, {done['verified'] / max(1, calls):.2f} verified per credit, "
              f"{done['elapsed']:.0f} s. {done.get('notice') or ''}", flush=True)


if __name__ == '__main__':
    main()
