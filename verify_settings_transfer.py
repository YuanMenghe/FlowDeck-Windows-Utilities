"""Exercise packaged runtimes with separate synthetic profiles and real sidecars."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

OUTPUT = Path(__file__).resolve().parent.parent
SIDECAR = "FlowDeck-settings.json"
LEGACY_BASIC_SHA256 = "28bc11b1829965114d9f879511204091f0001be8a41a419e78f469ea58119b77"

WORKER = r'''
import sys, os, json
from pathlib import Path
from unittest.mock import patch
patch("socket.socket.connect",side_effect=AssertionError("Settings migration must stay offline")).start()
sys.path.insert(0, str(Path.cwd()/'src'))
import portable_ui as p
import notes_ui
from text_flow import STEPS
mode=sys.argv[1]
base=Path(os.environ['LOCALAPPDATA'])/'FlowDeck'
assert base.parent.parent == Path.cwd().parent
base.mkdir(exist_ok=True,parents=True)
side=p.sidecar()
assert side==Path.cwd()/'FlowDeck-settings.json'
private=['HistoryLab/history-v1.bin','HistoryLab/clip-0000000000000001.bin',
         'screenshots/private.png','pins/private.png','ai-cache.bin',
         'Recordings/fixture-private-session/private-app-302.wav',
         'Recordings/fixture-private-session/录音说明.txt']
marker=b'private-canary-'+sys.argv[2].encode()
credentials=sys.argv[3]=='credentials'
credential_blob=None
translation_blob=None
forbidden=[b'fixture-source-token',b'fixture-destination-token',
           b'http://127.0.0.1:49321',b'http://127.0.0.1:49322']
if credentials:
    import siyuan
    assert siyuan.config_path()==base/'siyuan.dpapi'
    from urllib.parse import urlsplit
    name='source' if mode=='save' else 'destination'
    token='fixture-'+name+'-token'
    url=forbidden[2 if mode=='save' else 3].decode()
    expected=dict(url=url,token=token,notebook='')
    translation_path=base/'siliconflow.dpapi'
    translation_key=f'fixture-{name}-translation-key'.encode()
    forbidden.extend([b'fixture-source-translation-key',b'fixture-destination-translation-key'])
    if mode in ('save','populated'):
        siyuan.configure(url,token)
        if (Path.cwd()/'src/capture_translate.py').is_file():
            import capture_translate
            assert capture_translate.credential()==translation_path
            capture_translate.store_key(translation_key.decode())
        else:
            # A legacy peer can preserve an already existing local credential
            # file without running a translation feature from a newer version.
            translation_path.write_bytes(siyuan.dpapi(translation_key,True))
    if mode in ('save','populated','restore','restored'):
        assert siyuan.load_config()==expected
        assert siyuan.Client.from_config().u==urlsplit(url)
        credential_blob=siyuan.config_path().read_bytes()
        assert all(value not in credential_blob for value in forbidden)
        translation_blob=translation_path.read_bytes()
        assert all(value not in translation_blob for value in forbidden)
        forbidden.extend([credential_blob,translation_blob])
    else:
        assert siyuan.load_config()=={} and not siyuan.config_path().exists()
        assert not translation_path.exists()
else:
    private.extend(['siyuan.dpapi','siliconflow.dpapi'])
def check_credential_boundary():
    if not credentials:
        return
    if credential_blob is None:
        assert not siyuan.config_path().exists() and siyuan.load_config()=={}
        assert not translation_path.exists()
    else:
        assert siyuan.config_path().read_bytes()==credential_blob
        assert siyuan.load_config()==expected
        assert translation_path.read_bytes()==translation_blob
        assert siyuan.dpapi(translation_blob,False)==translation_key
    for file in [side,Path.cwd()/'manual.json',*(base/'layout-backups').glob('*.json')]:
        if file.is_file():
            assert not any(value in file.read_bytes() for value in forbidden),file.name
for file in private:
    f=base/file
    if mode in ('save','apply','populated','manual'):
        f.parent.mkdir(exist_ok=True,parents=True)
        f.write_bytes(marker)
    assert f.read_bytes()==marker
pins=[('word.exe','Office:Main')]
keys=list(p.DEFAULT_KEYS)
keys[3]=(6,16384,113,1)
flow=[next(iter(STEPS))]
layout=base/'layout.tsv'
if mode in ('read','restore','restored'):
    groups=p.current(layout)[1]
    old=mode=='restored'
    assert groups[0][0][1]==('本机旧设置' if old else '换机验证')
    assert groups.pages.bindings=={('excel.exe' if old else 'word.exe'):groups.pages[0][0]}
    assert p.current_pins(base/'pins.tsv')[1]==([('excel.exe','Excel:Local')] if old else pins)
    assert list(map(tuple,p.current_keys(base/'hotkeys.tsv')[1]))==list(map(tuple,p.DEFAULT_KEYS if old else keys))
    assert p.current_flow(base/'text-flow.json')[1]==([list(STEPS)[1]] if old else flow)
    assert p.current_theme(base/'theme.txt')[1]==('system' if old else 'dark')
    assert p.current_language(base/'language.txt')[1]==('zh' if old else 'en')
    print('reopened six sections')
    check_credential_boundary()
    if mode!='restore':sys.exit()
ui=notes_ui.Window()
ui.root.withdraw()
def click(label):
    choices={b.cget('text'):b for b in ui.buttons}
    assert label in choices,(label,list(choices),ui.msg.get())
    choices[label].invoke()
def snapshot():
    return {str(f.relative_to(base)):f.read_bytes() for f in base.rglob('*') if f.is_file()}
if mode=='populated':
    groups=p.current(layout)[1]
    groups[0][0]=(groups[0][0][0],'本机旧设置','设置')
    groups.pages.bindings['excel.exe']=groups.pages[0][0]
    p.layout.save(layout,None,groups,pages=groups.pages)
    (base/'pins.tsv').write_bytes(p._pin_bytes([('excel.exe','Excel:Local')]))
    (base/'hotkeys.tsv').write_text(''.join('\t'.join(map(str,row))+'\n' for row in p.DEFAULT_KEYS),'ascii')
    (base/'text-flow.json').write_text(json.dumps([list(STEPS)[1]]),'ascii')
    (base/'theme.txt').write_bytes(b'system')
    (base/'language.txt').write_bytes(b'zh')
if mode=='save':
    groups=p.current(layout)[1]
    groups[0][0]=(groups[0][0][0],'换机验证','设置')
    groups.pages.bindings['word.exe']=groups.pages[0][0]
    p.layout.save(layout,None,groups,pages=groups.pages)
    (base/'pins.tsv').write_bytes(p._pin_bytes(pins))
    (base/'hotkeys.tsv').write_text(''.join('\t'.join(map(str,row))+'\n' for row in keys),'ascii')
    (base/'text-flow.json').write_text(json.dumps(flow),'ascii')
    (base/'theme.txt').write_bytes(b'dark')
    (base/'language.txt').write_bytes(b'en')
    before=snapshot()
    p.present(ui)
    click('保存到程序旁')
    assert side.exists(),ui.msg.get()
    raw=side.read_bytes()
    assert marker not in raw and str(base).encode() not in raw
    assert b'fixture-private-session' not in raw and b'private-app-302' not in raw
    assert set(json.loads(raw))=={'format','version','groups','pages','bindings','pins','hotkeys','text_flow','theme','language'}
    assert snapshot()==before
    exported=Path.cwd()/'manual.json'
    with patch.object(p.filedialog,'asksaveasfilename',return_value=str(exported)):
        click('导出配置')
    assert json.loads(exported.read_bytes())==json.loads(raw)
    assert snapshot()==before
    assert marker not in exported.read_bytes()
elif mode=='repair_optional':
    before=snapshot()
    damaged={'theme.txt':b'invalid','language.txt':b'\xff','text-flow.json':b'['}
    for name,data in damaged.items():
        (base/name).write_bytes(data)
    corrupt=snapshot()
    p.present(ui)
    click('修复跳过的配置')
    with patch.object(p.filedialog,'askopenfilename',return_value=str(side)):
        click('选择备份')
    with patch.object(p.messagebox,'askyesno',return_value=False) as decline:
        click('留存并修复')
        decline.assert_called_once()
    assert snapshot()==corrupt
    with patch.object(p.messagebox,'askyesno',return_value=True) as confirm:
        click('留存并修复')
        confirm.assert_called_once()
    backup,=(base/'layout-backups').glob('damaged-*')
    assert {f.name:f.read_bytes() for f in backup.iterdir()}==damaged
    assert {k:v for k,v in snapshot().items() if backup not in (base/k).parents}==before
elif mode=='restore':
    backup,=(base/'layout-backups').glob('*.json')
    assert marker not in backup.read_bytes()
    before=snapshot()
    p.present(ui)
    with patch.object(p.filedialog,'askopenfilename',return_value=str(backup)):
        click('恢复备份')
    assert snapshot()==before
    with patch.object(p.messagebox,'askyesno',return_value=True) as confirm:
        click('备份并应用')
        confirm.assert_called_once()
    assert len(list((base/'layout-backups').glob('*.json')))==2,ui.msg.get()
    assert all(marker not in f.read_bytes() for f in (base/'layout-backups').glob('*.json'))
else:
    before=snapshot()
    p.present(ui)
    assert snapshot()==before
    def preview():
        if mode=='manual':
            with patch.object(p.filedialog,'askopenfilename',return_value=str(Path.cwd()/'manual.json')):
                click('导入并预览')
        else:
            click('预览随包配置')
    if mode=='manual':
        assert not side.exists()
        broken=Path.cwd()/'broken.json'
        broken.write_bytes((Path.cwd()/'manual.json').read_bytes()[:-7])
        with patch.object(p.filedialog,'askopenfilename',return_value=str(broken)):
            click('导入并预览')
        assert ui.msg.get() and snapshot()==before
        assert '备份并应用' not in {b.cget('text') for b in ui.buttons}
        broken.unlink()
    preview()
    click('取消')
    assert snapshot()==before
    preview()
    with patch.object(p.messagebox,'askyesno',return_value=False) as deny:
        click('备份并应用')
        deny.assert_called_once()
    assert snapshot()==before
    with patch.object(p.messagebox,'askyesno',return_value=True) as confirm:
        click('备份并应用')
        confirm.assert_called_once()
    assert layout.exists(),ui.msg.get()
    assert all((base/f).read_bytes()==marker for f in private)
    assert not any(b'private-canary-source' in data for data in snapshot().values())
check_credential_boundary()
ui.root.destroy()
'''


def run(app, profile, mode, credentials=False):
    env={k:os.environ[k] for k in ('SystemRoot','WINDIR','COMSPEC','TEMP','TMP') if k in os.environ}
    env.update(PATH=str(Path(env['WINDIR'])/'System32'),LOCALAPPDATA=str(profile),
               APPDATA=str(profile),USERPROFILE=str(profile))
    subprocess.run([app/'runtime/python.exe','-B','-X','utf8','-c',WORKER,mode,
                    'source' if mode=='save' else 'destination',
                    'credentials' if credentials else 'canary'],cwd=app,env=env,check=True,timeout=90)


def main(personal=False, *, compact=False, update=None, packages=OUTPUT, credentials=False, previous=None):
    if previous and (not compact or update or previous.resolve()==packages.resolve()):
        raise ValueError("Use --compact with a distinct previous release and no patches")
    report={'packages':{},'routes':[]}
    replacements={}
    if update is not None:
        if not (personal or compact):
            raise ValueError("Select Personal or Compact for an update check")
        report['update_sha256']=hashlib.sha256(update.read_bytes()).hexdigest()
        with zipfile.ZipFile(update) as patch:
            for name in patch.namelist():
                if not name.startswith('src/') or '/' in name[4:] or not name[4:-3].isidentifier() or not name.endswith('.py') or name in replacements:
                    raise ValueError("Expected unique Python modules under src")
                data=patch.read(name)
                if data.replace(b'\r\n',b'\n')!=(Path(__file__).parent/name).read_bytes().replace(b'\r\n',b'\n'):
                    raise ValueError("Patch and checkout differ")
                replacements[name]=data
        if 'src/portable_ui.py' not in replacements:
            raise ValueError("Missing migration module")
    with tempfile.TemporaryDirectory(prefix='flowdeck-move-') as folder:
        root=Path(folder)
        apps={}
        editions=('Personal','Personal-copy','Basic') if personal else ('Basic','Offline','Documents','OCR','Basic-MSVC')
        if compact:
            peer='Previous' if previous else 'Personal'
            editions=(peer,'Compact','Compact-copy')
        for edition in editions:
            package=edition.removesuffix('-copy')
            archive=packages/f'FlowDeck-{package}.zip'
            if package=='Previous':archive=previous/'FlowDeck-Compact.zip'
            with archive.open('rb') as f:
                report['packages'][package]=hashlib.file_digest(f,'sha256').hexdigest()
            if package in ('Personal','Compact','Previous'):
                metadata=json.loads(archive.with_suffix('.json').read_text('utf8'))
                if report['packages'][package]!=metadata['sha256']:raise ValueError("Unexpected archive digest")
            app=apps[edition]=root/('程序 '+edition)
            with zipfile.ZipFile(archive) as z:
                assert SIDECAR not in z.namelist()
                z.extractall(app)
            if package=='Basic' and report['packages'][package]==LEGACY_BASIC_SHA256:
                # Keep the exact historical peer intact to test real compatibility.
                continue
            if package in ('Personal','Compact'):
                for name,data in replacements.items():
                    if not (app/name).is_file():raise ValueError(name)
                    (app/name).write_bytes(data)
            actual=(app/'src/portable_ui.py').read_bytes()
            expected=(Path(__file__).parent/'src/portable_ui.py').read_bytes()
            if replacements and package in ('Personal','Compact'):
                expected=replacements['src/portable_ui.py']
            if package in ('Basic','Compact','Previous'):
                # Legacy archives predate the Windows Git checkout build.
                actual=actual.replace(b'\r\n',b'\n')
                expected=expected.replace(b'\r\n',b'\n')
            if package!='Previous':assert actual==expected
        routes=([('Personal','Personal-copy'),('Basic','Personal'),('Personal-copy','Basic')]
                if personal else [('Basic','Offline'),('Offline','Basic'),('Documents','OCR'),('OCR','Basic-MSVC'),('Basic-MSVC','Documents')])
        if compact:
            routes=[('Compact','Compact-copy'),(peer,'Compact'),('Compact-copy',peer)]
        for a,b in routes:
            src,dst=apps[a],apps[b]
            run(src,root/('原电脑 '+a),'save',credentials)
            shutil.copyfile(src/'manual.json',dst/'manual.json')
            for phase in ('manual','read'):
                run(dst,root/('手动导入 '+b),phase,credentials)
            assert (src/'manual.json').read_bytes()==(dst/'manual.json').read_bytes()
            for app in (src,dst):
                (app/'manual.json').unlink()
            shutil.copyfile(src/SIDECAR,dst/SIDECAR)
            for phase in ('apply','read','repair_optional','read'):
                run(dst,root/('新电脑 '+b),phase,credentials)
            for phase in ('populated','restore','restored'):
                run(dst,root/('已有配置 '+b),phase,credentials)
            assert (src/SIDECAR).read_bytes()==(dst/SIDECAR).read_bytes()
            for app in (src,dst):
                (app/SIDECAR).unlink()
            report['routes'].append([a,b])
            print('PASS',a,'->',b)
    report['checks']=['sidecar','manual export','manual import','truncated input rejected','cancel','decline','clean install','populated install',
                      'six sections after restart','backup restore after restart','private markers excluded']
    name='FlowDeck-Personal-transfer.json' if personal else 'FlowDeck-settings-transfer.json'
    if compact:
        name='FlowDeck-Compact-transfer.json'
    if credentials:
        report['checks']+=['real Windows DPAPI with offline fixture token',
                           'existing destination connection survives import, restore and restart',
                           'existing destination SiliconFlow credential survives import, restore and restart',
                           'clean destination stays disconnected',
                           'local credentials and URLs excluded from configuration exports and backups']
        name=name.replace('-transfer.json','-credential-transfer.json')
    if previous:name='upgrade-'+name
    result=update.parent/('updated-'+name) if update else packages/name
    result.write_text(json.dumps(report,indent=2),'utf8')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    versions=parser.add_mutually_exclusive_group()
    versions.add_argument('--personal',action='store_true',help='Exercise personal and basic packages in both directions')
    versions.add_argument('--compact',action='store_true')
    parser.add_argument('--previous',type=Path,help='Use another unmodified Compact release as the migration peer')
    parser.add_argument('--packages',type=Path,default=OUTPUT)
    parser.add_argument('--update',type=Path,help='Test a source-matched Python update in temporary copies only')
    parser.add_argument('--check-credentials',action='store_true',
                        help='Use synthetic settings saved by real Windows DPAPI, without connecting')
    args=parser.parse_args()
    main(args.personal,compact=args.compact,packages=args.packages,update=args.update,
         credentials=args.check_credentials,previous=args.previous)
