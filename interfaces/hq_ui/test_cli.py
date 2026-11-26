"""CLI安全边界测试；注入后端，不读取或操作实际业务进程。"""
import contextlib
import hashlib
import os
import importlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    cli=importlib.import_module('cli')
except ModuleNotFoundError:
    cli=None

class FakeBackend:
    def __init__(self,exe,pds):
        self.image=str(exe)
        self.creation=123456789012345678
        self.sent=[]
        self.values={13:'334',14:'2',17:'打开'}
        def row(hwnd,parent,owner,cls,cid,text,visible=True):
            return dict(hwnd=hwnd,pid=42,parent=parent,owner=owner,class_name=cls,control_id=cid,text=text,visible=visible,enabled=True,rect=[0,0,10,10])
        self.rows=[row(10,0,0,'Afx:0000000140000000:8:fixture',0,f'HqPDS - [{pds}]'),
                   row(11,10,10,'#32770',0,'工艺单'),
                   row(13,11,0,'Edit',3155,'334'),row(14,11,0,'ComboBox',3200,''),
                   row(15,11,0,'Button',3172,'打开'),row(16,11,0,'Button',3173,'保存'),
                   row(17,11,0,'Button',3178,'参数')]
    def get_process_image(self,pid):
        return self.image
    def get_process_creation_time(self,pid):
        return self.creation
    def enumerate_windows(self,pid,**kw):
        return [dict(row) for row in self.rows]
    def inspect_control(self,hwnd,**kw):
        row=next(r for r in self.rows if r['hwnd']==hwnd)
        result={'hwnd':hwnd,'class_name':row['class_name'],'text':self.values.get(hwnd,row['text'])}
        if row['class_name']=='ComboBox':result['selection_index']=2
        if row['class_name']=='Button':result['check_state']=0
        return result
    def get_text(self,hwnd,**kw):
        return self.values[hwnd]
    def set_text(self,hwnd,text,**kw):
        self.sent.append(('set',hwnd,text))
        self.values[hwnd]=text
        return {'status':'completed','lresult':1,'error':0}

class CliFixture(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(cli,'CLI模块尚未实现')
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name).resolve()
        self.workspace=self.base/'workspace'
        self.workspace.mkdir()
        self.exe=self.base/'HqPDS.exe'
        self.exe.write_bytes(b'test executable only')
        self.pds=self.workspace/'研究副本.pds'
        self.pds.write_bytes(b'fixture only')
        self.cxc=self.workspace/'input.CXC'
        self.cxc.write_bytes(b'\x0a\0\0\0payload')
        self.backend=FakeBackend(self.exe,self.pds)
        self.hash=hashlib.sha256(self.exe.read_bytes()).hexdigest()
        self.patch=patch.object(cli,'EXPECTED_IMAGE_SHA256',self.hash)
        self.patch.start()
        self.addCleanup(self.patch.stop)
    def invoke(self,command,*extra,workspace=None,exe=None,timeout_ms=1000):
        out=io.StringIO()
        # 假时钟场景固定使用1秒预算，独立于真实交互流程的默认预算。
        args=['--workspace',str(workspace or self.workspace),'--pid','42','--exe',str(exe or self.exe),'--timeout-ms',str(timeout_ms),command,*map(str,extra)]
        code=cli.main(args,backend=self.backend,stdout=out)
        self.assertEqual(len(out.getvalue().splitlines()),1,'stdout须为单条JSON')
        return code,json.loads(out.getvalue())

class CliTests(CliFixture):
    def test_inspect_returns_bound_identity_and_exact_windows(self):
        code,result=self.invoke('inspect')
        self.assertEqual(code,0)
        self.assertEqual(result['status'],'observed')
        self.assertEqual(result['identity']['creation_time'],123456789012345678)
        self.assertEqual(result['main_window']['hwnd'],10)
        self.assertEqual(result['craft_window']['hwnd'],11)
        self.assertTrue(result['experimental'])
        self.assertNotIn('success',result)
    def test_read_fields_contains_ordinary_controls_only(self):
        code,result=self.invoke('read-fields')
        self.assertEqual(code,0)
        fields={r['control_id']:r for r in result['fields']}
        self.assertEqual(fields[3155]['text'],'334')
        self.assertEqual(fields[3200]['selection_index'],2)
        self.assertFalse(result['table_read'])
        self.assertEqual(self.backend.sent,[])
    def test_set_only_verified_edit_and_reads_back(self):
        code,result=self.invoke('set-field','--control-id','3155','--value','336')
        self.assertEqual(code,0)
        self.assertEqual(result['status'],'field_readback')
        self.assertEqual(result['after'],'336')
        self.assertEqual(self.backend.sent,[('set',13,'336')])
        for args in [('--control-id','3156','--value','1'),('--control-id','3155','--value','0'),('--control-id','3155','--value','100001'),('--control-id','3155','--value','1.5')]:
            code,result=self.invoke('set-field',*args)
            self.assertEqual(code,2)
        self.assertEqual(len(self.backend.sent),1)
    def test_disabled_main_with_unique_owned_enabled_craft_allows_read_and_set(self):
        # 来源：12-fileloader-stable.json。保留模态关系，路径/PID使用测试替身。
        self.backend.rows[0]['enabled']=False
        self.assertTrue(self.backend.rows[1]['enabled'])
        code,observed=self.invoke('read-fields')
        self.assertEqual(code,0)
        self.assertEqual(observed['status'],'observed')
        code,written=self.invoke('set-field','--control-id','3155','--value','336')
        self.assertEqual(code,0)
        self.assertEqual(written['status'],'field_readback')
        self.assertEqual(written['after'],'336')
        self.assertEqual(self.backend.sent,[('set',13,'336')])
    def test_disabled_craft_is_refused_even_when_main_enabled_state_varies(self):
        self.backend.rows[1]['enabled']=False
        for main_enabled in (True,False):
            self.backend.rows[0]['enabled']=main_enabled
            code,result=self.invoke('set-field','--control-id','3155','--value','336')
            self.assertEqual(code,2)
            self.assertEqual(result['error']['code'],'disabled_window')
        self.assertEqual(self.backend.sent,[])
    def test_disabled_main_still_refuses_extra_modal_and_wrong_craft_owner(self):
        self.backend.rows[0]['enabled']=False
        self.backend.rows.append(dict(self.backend.rows[1],hwnd=99,text='额外模态'))
        code,result=self.invoke('set-field','--control-id','3155','--value','336')
        self.assertEqual(code,2)
        self.assertEqual(result['error']['code'],'other_modal')
        self.backend.rows.pop()
        self.backend.rows[1]['owner']=999
        code,result=self.invoke('read-fields')
        self.assertEqual(code,2)
        self.assertEqual(result['error']['code'],'craft_owner_mismatch')
        self.assertEqual(self.backend.sent,[])
    def test_wrong_image_path_or_hash_are_refused(self):
        other=self.base/'other.exe'
        other.write_bytes(b'other')
        for supplied in (other,self.exe):
            self.backend.image=str(other)
            code,result=self.invoke('inspect',exe=supplied)
            self.assertEqual(code,2)
            self.assertEqual(result['status'],'refused')
        self.assertEqual(self.backend.sent,[])
    def test_outside_pds_or_wrong_title_is_refused(self):
        outside=self.base/'outside.pds'
        outside.write_bytes(b'original')
        for title in (f'HqPDS - [{outside}]','HqPDS - [研究副本.pds]',f'HqPDS - [{self.pds}] trailing'):
            self.backend.rows[0]['text']=title
            self.assertEqual(self.invoke('read-fields')[0],2)
    def test_ambiguous_main_craft_controls_and_other_modal_are_refused(self):
        import copy
        baseline=copy.deepcopy(self.backend.rows)
        for index in (0,1,2,4):
            self.backend.rows=copy.deepcopy(baseline)
            duplicate=dict(self.backend.rows[index],hwnd=999)
            self.backend.rows.append(duplicate)
            self.assertEqual(self.invoke('set-field','--control-id','3155','--value','336')[0],2)
        self.backend.rows=copy.deepcopy(baseline)
        self.backend.rows.append(dict(baseline[1],hwnd=998,text='未知模态'))
        self.assertEqual(self.invoke('read-fields')[0],2)
        self.assertEqual(self.backend.sent,[])
    def test_retained_pure_payload_preflight_rejects_invalid_files_without_sending(self):
        outside=self.base/'outside.CXC'
        outside.write_bytes(self.cxc.read_bytes())
        invalid=[outside,self.workspace/'missing.CXC']
        for name,raw in [('empty.CXC',b''),('short.CXC',b'abc'),('bad.CXC',b'\x09\0\0\0'),('wrong.bin',b'\x0a\0\0\0')]:
            p=self.workspace/name;p.write_bytes(raw);invalid.append(p)
        huge=self.workspace/'huge.CXC'
        with huge.open('wb') as f:f.truncate(8*1024*1024+1)
        invalid.append(huge)
        for p in invalid:
            with self.subTest(path=str(p)):
                with self.assertRaises(cli.Refusal):
                    cli.preflight_cxc(p,self.workspace)
        payload,evidence=cli.preflight_cxc(self.cxc,self.workspace)
        self.assertEqual(payload,b'\x0a\0\0\0payload')
        self.assertFalse(evidence['full_format_validated'])
        self.assertEqual(evidence['sha256'],hashlib.sha256(payload).hexdigest())
        self.assertEqual(self.backend.sent,[])
        self.assertFalse((self.workspace/'.hengqiang-bridge').exists())
    def test_workspace_is_explicit_and_must_exist(self):
        self.assertEqual(self.invoke('inspect',workspace=self.base/'missing')[0],2)
        out=io.StringIO()
        self.assertEqual(cli.main(['--pid','42','--exe',str(self.exe),'inspect'],backend=self.backend,stdout=out),2)
        self.assertEqual(json.loads(out.getvalue())['status'],'refused')
    def test_creation_time_change_before_write_is_refused(self):
        calls=[]
        def created(pid):
            calls.append(pid)
            return 100 if len(calls)==1 else 101
        self.backend.get_process_creation_time=created
        self.assertEqual(self.invoke('set-field','--control-id','3155','--value','336')[0],2)
        self.assertEqual(self.backend.sent,[])
    def test_wrong_field_class_and_missing_signature_are_refused(self):
        self.backend.rows[2]['class_name']='Static'
        self.assertEqual(self.invoke('set-field','--control-id','3155','--value','336')[0],2)
        self.backend.rows=[r for r in self.backend.rows if r['control_id']!=3178]
        self.assertEqual(self.invoke('inspect')[0],2)
        self.assertEqual(self.backend.sent,[])
    def test_saved_craft_caption_requires_exact_workspace_cxc_path(self):
        self.backend.rows[1]['text']=f'工艺单 - {self.cxc}'
        self.assertEqual(self.invoke('read-fields')[0],0)
        outside=self.base/'outside.CXC'
        outside.write_bytes(self.cxc.read_bytes())
        for title in (f'工艺单 - {outside}','工艺单 - input.CXC',f'工艺单 extra - {self.cxc}',f'工艺单 - {self.pds}'):
            self.backend.rows[1]['text']=title
            self.assertEqual(self.invoke('inspect')[0],2)
    @unittest.skipUnless(os.name == "nt", "需要 Windows 原生进程 API")
    def test_creation_time_native_reader_only_reads_own_test_process(self):
        import os
        # 此测试只查询当前测试解释器，绝不查询业务PID。
        backend=cli.NativeBackend()
        created=backend.get_process_creation_time(os.getpid())
        self.assertIsInstance(created,int)
        self.assertGreater(created,0)
        self.assertEqual(backend.get_process_creation_time(os.getpid()),created)
    def test_ordinary_read_fields_passes_remaining_command_budget(self):
        clock=FakeClock()
        inspect_real=self.backend.inspect_control
        def slow(hwnd,**kw):
            clock.now+=min(.4,kw['timeout_ms']/1000)
            return inspect_real(hwnd,**kw)
        self.backend.inspect_control=slow
        with patch.object(cli,'time',clock):
            code,result=self.invoke('read-fields')
        self.assertEqual(code,3)
        self.assertLessEqual(clock.now,1.01)
        self.assertNotIn('fields',result)
        self.assertEqual(self.backend.sent,[])

class SaveBackend(FakeBackend):
    def __init__(self,exe,pds,mode='normal'):
        super().__init__(exe,pds)
        self.mode=mode
        self.stage='initial'
        self.polls=0
        self.clock=None
        self.phase_at=0
    def post_message(self,hwnd,msg,wparam=0,lparam=0,**kw):
        self.sent.append(('post',hwnd,msg,wparam,lparam))
        self.phase_at=self.clock.now if self.clock else 0
        if msg!=0x111:
            raise AssertionError('非活动应用场景只接受父对话框WM_COMMAND，不接受BM_CLICK')
        if (hwnd,wparam,lparam)==(11,3173,16):
            self.stage='opening'
        elif (hwnd,wparam,lparam)==(20,1,23):
            self.stage='submitted'
        else:
            raise AssertionError('错误保存父对话框/控件ID/控件HWND')
        return {'status':'posted','error':0}
    def enumerate_windows(self,pid,**kw):
        rows=super().enumerate_windows(pid,**kw)
        if self.stage=='initial' or self.mode=='no_dialog':
            return rows
        if self.mode=='two_slow_phases' and self.stage=='opening' and self.clock.now-self.phase_at<.65:
            rows[1]['enabled']=False
            return rows
        if self.stage=='submitted':
            if self.mode=='exit_after_submit':
                raise OSError('模拟目标进程退出')
            if self.mode in ('normal','bad_header','pid_reused') or (self.mode=='two_slow_phases' and self.clock.now-self.phase_at>=.65):
                target=Path(self.values[22])
                target.write_bytes(b'\x09\0\0\0bad-header' if self.mode=='bad_header' else b'\x0a\0\0\0saved-file')
                if self.mode=='pid_reused':
                    self.creation+=1
                rows[1]['text']=f'工艺单 - {target}'
                return rows
        rows[1]['enabled']=False
        def row(hwnd,parent,owner,cls,cid,text):
            return dict(hwnd=hwnd,pid=42,parent=parent,owner=owner,class_name=cls,control_id=cid,text=text,visible=True,enabled=True,rect=[0,0,1,1])
        rows.extend([row(20,11,11,'#32770',0,'另存为'),row(21,20,0,'ComboBoxEx32',0,''),
                     row(22,21,0,'Edit',1001,''),row(23,20,0,'Button',1,'保存(&S)')])
        self.values.setdefault(22,'old.CXC')
        if self.mode=='two_modals':
            rows.append(row(24,11,11,'#32770',0,'另存为'))
        if self.mode=='two_edits':
            rows.append(row(25,21,0,'Edit',1001,''))
        if self.mode=='two_buttons':
            rows.append(row(26,20,0,'Button',1,'保存(&S)'))
        if self.mode=='wrong_edit_version':
            rows[-2]['control_id']=1148
        return rows

class FakeClock:
    def __init__(self):self.now=0
    def monotonic(self):return self.now
    def sleep(self,seconds):self.now+=seconds

class SaveCliTests(CliFixture):
    def setUp(self):
        super().setUp()
        self.backend=SaveBackend(self.exe,self.pds)
        self.clock=FakeClock()
        self.backend.clock=self.clock
        self.clock_patch=patch.object(cli,'time',self.clock,create=True)
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)
    def test_save_new_file_uses_parent_commands_and_reports_file_only(self):
        output=self.workspace/'new.CXC'
        code,result=self.invoke('save-cxc','--file',output)
        self.assertEqual(code,0)
        self.assertEqual(result['status'],'file_observed')
        self.assertEqual(output.read_bytes(),b'\x0a\0\0\0saved-file')
        self.assertEqual(result['file']['sha256'],hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertIsNone(result['reopened'])
        self.assertTrue(any(r['control_id']==3155 and r['text']=='334' for r in result['fields']))
        self.assertEqual(self.backend.sent,[('post',11,0x111,3173,16),('set',22,str(output)),('post',20,0x111,1,23)])
    def test_save_refuses_overwrite_outside_and_windows_ambiguous_names_before_click(self):
        output=self.workspace/'existing.CXC'
        output.write_bytes(b'original')
        invalid=[str(output),str(self.base/'outside.CXC'),str(self.workspace/'bad.CXC '),
                 str(self.workspace/'bad.CXC.'),str(self.workspace/'new.CXC:stream'),
                 str(self.workspace/'CON.CXC'),str(self.workspace/'new.bin')]
        for path in invalid:
            with self.subTest(path=path):
                code,result=self.invoke('save-cxc','--file',path)
                self.assertEqual(code,2)
                self.assertEqual(result['status'],'refused')
        self.assertEqual(output.read_bytes(),b'original')
        self.assertEqual(self.backend.sent,[])
    def test_save_modal_and_edit_ambiguity_never_submit(self):
        for mode in ('two_modals','two_edits','two_buttons','wrong_edit_version'):
            with self.subTest(mode=mode):
                self.backend=SaveBackend(self.exe,self.pds,mode)
                code,result=self.invoke('save-cxc','--file',self.workspace/f'{mode}.CXC')
                self.assertEqual(code,3)
                self.assertEqual(result['status'],'unknown')
                self.assertEqual(self.backend.sent,[('post',11,0x111,3173,16)])
    def test_save_timeout_and_process_exit_after_submit_are_unknown_without_retry(self):
        for mode in ('no_dialog','never_closes','exit_after_submit'):
            with self.subTest(mode=mode):
                self.backend=SaveBackend(self.exe,self.pds,mode)
                code,result=self.invoke('save-cxc','--file',self.workspace/f'{mode}.CXC')
                self.assertEqual(code,3)
                self.assertEqual(result['status'],'unknown')
                posts=[s for s in self.backend.sent if s[0]=='post']
                self.assertEqual(len(posts),1 if mode=='no_dialog' else 2)
                self.assertLessEqual(self.clock.now,3.01)
    def test_save_uses_one_deadline_across_both_wait_phases(self):
        self.backend.mode='two_slow_phases'
        output=self.workspace/'one-deadline.CXC'
        code,result=self.invoke('save-cxc','--file',output)
        self.assertEqual(code,3)
        self.assertEqual(result['status'],'unknown')
        self.assertEqual(result['stage'],'save_submitted')
        self.assertFalse(output.exists())
        self.assertLessEqual(self.clock.now,1.01)
        self.assertEqual(len([s for s in self.backend.sent if s[0]=='post']),2)
    def test_save_output_race_does_not_submit(self):
        output=self.workspace/'race.CXC'
        original=self.backend.set_text
        def race(hwnd,text,**kw):
            call=original(hwnd,text,**kw)
            output.write_bytes(b'competitor')
            return call
        self.backend.set_text=race
        code,result=self.invoke('save-cxc','--file',output)
        self.assertEqual(code,3)
        self.assertEqual(result['error']['code'],'output_exists')
        self.assertEqual(output.read_bytes(),b'competitor')
        self.assertEqual(len([s for s in self.backend.sent if s[0]=='post']),1)
    def test_save_existing_file_without_valid_header_or_original_process_stays_unknown(self):
        for mode in ('bad_header','pid_reused'):
            with self.subTest(mode=mode):
                self.backend=SaveBackend(self.exe,self.pds,mode)
                output=self.workspace/f'{mode}.CXC'
                code,result=self.invoke('save-cxc','--file',output)
                self.assertEqual(code,3)
                self.assertEqual(result['status'],'unknown')
                self.assertEqual(result['stage'],'save_submitted')
                self.assertTrue(output.exists())
                self.assertEqual(len([s for s in self.backend.sent if s[0]=='post']),2)
    def test_save_path_readback_mismatch_does_not_submit(self):
        output=self.workspace/'mismatch.CXC'
        self.backend.get_text=lambda hwnd,**kw:'different.CXC'
        code,result=self.invoke('save-cxc','--file',output)
        self.assertEqual(code,3)
        self.assertEqual(result['error']['code'],'save_path_readback_mismatch')
        self.assertEqual(len([s for s in self.backend.sent if s[0]=='post']),1)
    def test_save_rechecks_path_after_refresh_immediately_before_submit(self):
        output=self.workspace/'intended.CXC'
        alternate=self.workspace/'changed.CXC'
        enumerate_real=self.backend.enumerate_windows
        opening_calls=[]
        def changed(pid,**kw):
            rows=enumerate_real(pid,**kw)
            if self.backend.stage=='opening':
                opening_calls.append(1)
                if len(opening_calls)>=2:
                    self.backend.values[22]=str(alternate)
            return rows
        self.backend.enumerate_windows=changed
        code,result=self.invoke('save-cxc','--file',output)
        self.assertEqual(code,3)
        self.assertEqual(result['error']['code'],'save_path_readback_mismatch')
        self.assertEqual(len([s for s in self.backend.sent if s[0]=='post']),1)
        self.assertFalse(alternate.exists())
    def test_reserved_superscript_device_names_are_rejected_without_opening(self):
        for prefix in ('COM','LPT'):
            for digit in '¹²³':
                with self.subTest(prefix=prefix,digit=digit):
                    with self.assertRaises(cli.Refusal):
                        cli.new_cxc_path(str(self.workspace/f'{prefix}{digit}.CXC'),self.workspace)

if __name__=='__main__':
    unittest.main()
