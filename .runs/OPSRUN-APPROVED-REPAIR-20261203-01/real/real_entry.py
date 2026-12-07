"""One fault, one healthy; pauses with a durable request before human approval."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from contextlib import contextmanager
from scripts.repair_batch_support import RepairLedger, AuditedClient

OUT = Path(__file__).resolve().parent
ROOT = Path('/home/siencloud/opsrun-fixture-r2-v01')


def save(name, value):
    with (OUT / name).open('x', encoding='utf-8') as f:
        json.dump(value, f, indent=2); f.flush(); os.fsync(f.fileno())


@contextmanager
def exclusive():
    import fcntl
    with (OUT / 'controller.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def frozen():
    from eval.fixtures.docker_client import bundle_hash
    m = json.loads((OUT / 'manifest.json').read_text())
    assert bundle_hash() == m['fixture_bundle']
    for n, h in m['files'].items():
        assert hashlib.sha256((OUT / n).read_bytes()).hexdigest() == h, n
    return m


def fixture(stage, label, op, phase=None):
    argv = [sys.executable, '-B', '-m', 'eval.fixtures.cli', op,
            '--registration', str(OUT / 'registration.json'), '--state', str(OUT / (stage+'-state.json'))]
    if phase:
        argv += ['--phase', phase]
    try:
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=320)
        receipt = dict(argv=argv, returncode=p.returncode, stdout=p.stdout, stderr=p.stderr)
    except subprocess.TimeoutExpired:
        receipt = dict(argv=argv, returncode=None, stdout='', stderr='unknown fixture result')
    save(stage+'-'+label+'.json', receipt)
    if receipt['returncode'] is None:
        raise TimeoutError(label)
    if receipt['returncode']:
        raise RuntimeError(label)


def cleanup(stage):
    statepath = OUT / (stage+'-state.json')
    if not statepath.exists():
        return
    state = json.loads(statepath.read_text())
    # An unknown lifecycle receipt is not permission to replay a fixture action.
    for p in OUT.glob(stage+'-*.json'):
        r = json.loads(p.read_text())
        if isinstance(r, dict) and 'argv' in r and r.get('returncode') is None:
            raise RuntimeError('unknown fixture; reconcile before cleanup')
    if state['status'] in ('ready', 'fault') and not state['quarantined']:
        fixture(stage, 'reset', 'reset')
        fixture(stage, 'oracle-recovered', 'verify', 'recovered')
    state = json.loads(statepath.read_text())
    if (state.get('containers') and state.get('network_id') and
            state['status'] in ('ready','fault','operation_failed','reset_failed')):
        fixture(stage, 'cleanup', 'cleanup')


def manager(stage):
    from eval.fixtures.docker_client import Docker
    from eval.oracles.fixture import Oracle
    from opsrun.repair import Repair
    backend = Docker()
    return Repair(OUT / 'repair.sqlite', backend,
                  json.loads((OUT / 'registration.json').read_text()),
                  json.loads((OUT / (stage+'-state.json')).read_text()), Oracle(backend))


def diagnose(stage, ledger):
    from eval.fixtures.docker_client import Docker
    from opsrun.model_graph import run_model
    from opsrun.tools import Tools
    save(stage+'-task-intent.json', {'stage':stage, 'at':time.time()})
    ledger.begin(stage)
    for op in ('init','build','prepare'):
        fixture(stage, op, op)
    if stage == 'fault':
        fixture(stage, 'inject-fault', 'inject-fault')
    fixture(stage, 'oracle-pre', 'verify', stage)
    m = manager(stage)
    cfg = json.loads((OUT / 'model-config.json').read_text())
    client = AuditedClient(cfg, round_ledger=ledger)
    tools = Tools(Docker(), m.reg, m.state, seconds=90)
    result = run_model(tools, client, repair=m, task_id='OPSRUN-APPROVED-REPAIR-20261203-01:'+stage)
    save(stage+'-model-result.json', result)
    fixture(stage, 'oracle-post', 'verify', stage)
    return result


def healthy(ledger):
    try:
        diagnose('healthy', ledger)
    finally:
        cleanup('healthy')


def audit(label, expect_empty):
    from eval.fixtures.docker_client import Docker
    b = Docker()
    end = time.monotonic()+25
    pre = json.loads((OUT/'preflight.json').read_text())
    manifest = json.loads((OUT/'manifest.json').read_text())
    reg = json.loads((ROOT/'.runs/registration.json').read_text())
    containers, networks = b.inventory(reg,end)
    port = subprocess.check_output(['ss','-H','-ltn','sport = :18765'],text=True).strip()
    fmt = '{"id":{{json .Id}},"image":{{json .Image}},"running":{{json .State.Running}},"started":{{json .State.StartedAt}},"restarts":{{json .RestartCount}}}'
    protected = {n:json.loads(b.command(['container','inspect','--format',fmt,n],end))
                 for n in pre['protected_before']}
    record = {'containers':sorted(containers),'networks':sorted(networks),'port':port,
              'protected_unchanged':protected==pre['protected_before'],
              'registration_unchanged':hashlib.sha256((ROOT/'.runs/registration.json').read_bytes()).hexdigest()==manifest['registration_sha256'],
              'deployed_unchanged':all(hashlib.sha256((ROOT/n).read_bytes()).hexdigest()==h for n,h in manifest['deployed_before'].items()),
              'expect_empty':expect_empty}
    save(label+'.json',record)
    assert all(record[k] for k in ('protected_unchanged','registration_unchanged','deployed_unchanged'))
    if expect_empty:
        assert not containers and not networks and not port
    else:
        m = manager('fault'); b.validate(m.reg,m.state,end)


def prepare():
    lock = frozen()
    ledger = RepairLedger(OUT/'request-ledger.json', lock['history'])
    pending = False
    try:
        result = diagnose('fault',ledger)
        view = result.get('repair',{})
        if view.get('status') == 'pending':
            save('pending-request.json', view)
            log = (OUT/'expiry-watch.log').open('xb')
            p = subprocess.Popen([sys.executable,'-B',str(OUT/'real_entry.py'),'expire'],
                                 cwd=OUT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
            log.close()
            save('expiry-watch.json',{'pid':p.pid,'expires_at':view['expires_at']})
            pending = True
    finally:
        if not pending:
            cleanup('fault')
        audit('pending-audit' if pending else 'fault-end-audit',not pending)
    if not pending:
        ledger = RepairLedger.resume(OUT/'request-ledger.json')
        healthy(ledger)
        audit('final-audit',True)


def approved():
    from opsrun.model_graph import resume_repair
    frozen()
    ledger = RepairLedger.resume(OUT/'request-ledger.json')
    view = json.loads((OUT/'pending-request.json').read_text())
    approval = json.loads((OUT/'user-approval.json').read_text())
    assert approval['action_id']==view['action_id'] and approval['request_sha256']==view['request_sha256']
    assert approval['source']=='user-chat' and approval['message'] and approval['decision'] in ('approve','reject')
    m = manager('fault')
    m.decide(view['action_id'],view['request_sha256'],approval['decision'],'user-chat:'+approval['message'])
    action = resume_repair(m,view['action_id'])
    save('repair-result.json',action)
    if action['status'] in ('intent','unknown'):
        audit('unknown-write-audit',False)
        return
    cleanup('fault')
    save('fault-complete.json',{'status':action['status'],'at':time.time()})
    try:
        healthy(ledger)
    finally:
        audit('final-audit',True)


def expire():
    view=json.loads((OUT/'pending-request.json').read_text())
    while time.time()<view['expires_at']:
        if (OUT/'fault-complete.json').exists() or (OUT/'repair-result.json').exists():
            return
        time.sleep(min(10,max(.01,view['expires_at']-time.time())))
    with exclusive():
        m=manager('fault')
        current=m.view(view['action_id'])
        if current['status']!='pending':
            return
        m.decide(view['action_id'],view['request_sha256'],'reject','system:approval deadline expired')
        save('expiry-result.json',m.view(view['action_id']))
        cleanup('fault')
        audit('expiry-audit',True)


if __name__=='__main__':
    os.environ['LANGSMITH_TRACING']='false';os.environ['LANGCHAIN_TRACING_V2']='false'
    if sys.argv[1:] == ['expire']:
        expire()
    else:
        with exclusive():
            {'prepare':prepare,'approved':approved}[sys.argv[1]]()
