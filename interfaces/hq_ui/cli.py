"""恒强原生接口实验 CLI。回执、字段回读和业务解析是不同证据层级。"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import struct
import sys
import time

EXPECTED_IMAGE_SHA256='ea0013d8ebad5e803c88432a0ef65a7c35d7ffde1809830f83cdc2205e4badeb'
MAX_CXC_BYTES=8*1024*1024
ORDINARY_CLASSES={'edit','combobox','button'}

class Refusal(ValueError):
    def __init__(self,code,message):
        self.code=code
        super().__init__(message)

class JsonArgumentParser(argparse.ArgumentParser):
    def error(self,message):
        raise Refusal('invalid_arguments',message)

def file_sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()

def existing_absolute(path, *, directory=False):
    candidate=Path(path)
    if not candidate.is_absolute():
        raise Refusal('absolute_path_required',f'必须使用完整绝对路径：{path}')
    try:
        candidate=candidate.resolve(strict=True)
    except OSError as exc:
        raise Refusal('path_missing',f'路径不存在或无法读取：{path}') from exc
    if not (candidate.is_dir() if directory else candidate.is_file()):
        raise Refusal('wrong_path_type',f'路径类型不符：{path}')
    return candidate

def within_workspace(path,workspace):
    try:
        path.relative_to(workspace)
    except ValueError as exc:
        raise Refusal('outside_workspace',f'路径不在明确指定的研究 workspace 内：{path}') from exc
    return path

def preflight_cxc(path,workspace):
    source=within_workspace(existing_absolute(path),workspace)
    if source.suffix.casefold()!='.cxc':
        raise Refusal('wrong_extension','只接受实际扩展名为 .CXC 的文件')
    # 用同一打开句柄核对大小并有界读入，避免先stat后无限读取的大小竞态。
    with source.open('rb') as stream:
        size=os.fstat(stream.fileno()).st_size
        if not 4 <= size <= MAX_CXC_BYTES:
            raise Refusal('payload_size','CXC预检长度必须在4字节至8MiB')
        payload=stream.read(MAX_CXC_BYTES+1)
    if len(payload)!=size or not 4 <= len(payload) <= MAX_CXC_BYTES:
        raise Refusal('payload_changed','CXC读取期间长度改变')
    marker=struct.unpack_from('<I',payload)[0]
    if marker not in (8,10):
        raise Refusal('payload_header','首个小端U32仅接受8或10；此项不构成完整格式验证')
    return payload,{'path':str(source),'length':len(payload),'first_u32':marker,
                    'sha256':hashlib.sha256(payload).hexdigest(),'full_format_validated':False}

def new_cxc_path(path,workspace):
    """对Win32会归一化或解释为设备/ADS的名称先做词法拒绝，再解析父目录。"""
    raw=str(path)
    win=PureWindowsPath(raw)
    if not Path(raw).is_absolute() or raw.startswith(('\\\\?\\','\\\\.\\')) or raw.endswith(('\\','/')):
        raise Refusal('invalid_output_path','输出必须为普通完整绝对文件路径')
    reserved={'CON','PRN','AUX','NUL',*(f'COM{i}' for i in '123456789¹²³'),*(f'LPT{i}' for i in '123456789¹²³')}
    components=re.split(r'[\\/]+',raw[2:] if re.match(r'^[A-Za-z]:',raw) else raw)
    for part in (part for part in components if part):
        if part in ('.','..') or part.endswith(('.',' ')) or re.search(r'[<>:"|?*\x00-\x1f]',part) or part.split('.')[0].rstrip(' .').upper() in reserved:
            raise Refusal('invalid_output_path','拒绝尾点/尾空格、ADS、设备名或歧义路径组件')
    if win.suffix.casefold()!='.cxc':
        raise Refusal('wrong_extension','另存目标的实际扩展名必须为.CXC')
    candidate=Path(raw)
    parent=within_workspace(existing_absolute(candidate.parent,directory=True),workspace)
    output=parent/candidate.name
    if os.path.lexists(output):
        raise Refusal('output_exists','另存目标已存在；不覆盖任何现有文件')
    return output

class NativeBackend:
    """只在显式运行命令时加载本地 API；测试可整体替换此依赖。"""
    def __init__(self):
        import win32_api
        self.api=win32_api
    def __getattr__(self,name):
        return getattr(self.api,name)
    def get_process_creation_time(self,pid):
        import ctypes as C
        from ctypes import wintypes as W
        kernel=C.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD]
        kernel.OpenProcess.restype=W.HANDLE
        kernel.GetProcessTimes.argtypes=[W.HANDLE,C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME)]
        kernel.GetProcessTimes.restype=W.BOOL
        kernel.CloseHandle.argtypes=[W.HANDLE]
        kernel.CloseHandle.restype=W.BOOL
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:
            raise C.WinError(C.get_last_error())
        try:
            created,exited,kernel_time,user_time=(W.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle,C.byref(created),C.byref(exited),C.byref(kernel_time),C.byref(user_time)):
                raise C.WinError(C.get_last_error())
            return (created.dwHighDateTime<<32)|created.dwLowDateTime
        finally:
            kernel.CloseHandle(handle)

class Controller:
    def __init__(self,args,backend):
        self.args=args
        self.backend=backend
        self.deadline=None
        self._cached_image_hash=None
        self.workspace=existing_absolute(args.workspace,directory=True)
        self.exe=existing_absolute(args.exe)
        if not 0 < args.pid <= 0xFFFFFFFF:
            raise Refusal('invalid_pid','PID必须为正DWORD')
    def identity(self):
        self.remaining_timeout()
        actual=existing_absolute(self.backend.get_process_image(self.args.pid))
        if actual!=self.exe:
            raise Refusal('image_path_mismatch','PID的完整映像路径不等于 --exe')
        digest=self._cached_image_hash if self._cached_image_hash is not None else file_sha256(actual)
        if digest!=EXPECTED_IMAGE_SHA256:
            raise Refusal('image_hash_mismatch','映像SHA256不符合本轮固定研究版本')
        if self.args.command=='save-cxc':
            self._cached_image_hash=digest
        created=self.backend.get_process_creation_time(self.args.pid)
        if not isinstance(created,int) or not 0 < created < 1<<64:
            raise Refusal('creation_time_unavailable','无法取得有效Windows进程创建时间')
        self.remaining_timeout()
        return {'pid':self.args.pid,'exe':str(actual),'exe_sha256':digest,'creation_time':created}
    def remaining_timeout(self):
        if self.deadline is None:
            return self.args.timeout_ms
        remaining=self.deadline-time.monotonic()
        if remaining<=0:
            raise TimeoutError('命令单一执行期限已到，不重发')
        return max(1,int(remaining*1000))
    def pause(self):
        time.sleep(min(.05,self.remaining_timeout()/1000))
    def context(self):
        identity=self.identity()
        rows=self.backend.enumerate_windows(self.args.pid,timeout_ms=self.remaining_timeout())
        if any(r.get('pid')!=self.args.pid for r in rows):
            raise Refusal('window_pid_mismatch','窗口清单混入其他PID')
        mains=[r for r in rows if r.get('parent')==0 and r.get('owner')==0 and r.get('visible')
               and r.get('class_name','').startswith('Afx:') and (r.get('text') or '').startswith('HqPDS - [')]
        if len(mains)!=1:
            raise Refusal('main_window_ambiguous','必须恰好有一个可见、无owner的HqPDS主框架')
        main=mains[0]
        title=re.fullmatch(r'HqPDS - \[(.+)\]',main.get('text') or '')
        if not title:
            raise Refusal('pds_title_unverified','主窗口标题未显示可核验的完整PDS路径')
        pds=within_workspace(existing_absolute(title.group(1)),self.workspace)
        if pds.suffix.casefold()!='.pds':
            raise Refusal('pds_title_unverified','主窗口标题没有指向 .pds 研究副本')
        crafts=[r for r in rows if r.get('visible') and r.get('class_name')=='#32770'
                and (r.get('text')=='工艺单' or (r.get('text') or '').startswith('工艺单 - '))]
        if len(crafts)!=1:
            raise Refusal('craft_window_ambiguous','必须恰好有一个可见工艺单对话框')
        craft=crafts[0]
        if craft['text']!='工艺单':
            craft_cxc=within_workspace(existing_absolute(craft['text'][len('工艺单 - '):]),self.workspace)
            if craft_cxc.suffix.casefold()!='.cxc':
                raise Refusal('craft_caption_unverified','已命名工艺单标题必须指向workspace内实际.CXC文件')
        if craft.get('owner')!=main['hwnd'] or craft.get('parent') not in (0,main['hwnd']):
            raise Refusal('craft_owner_mismatch','工艺单不属于已核验主框架')
        # 已有稳定快照显示标准工艺单会禁用其主框架；其owner和唯一性已在上方核验。
        if not craft.get('enabled'):
            raise Refusal('disabled_window','工艺单已禁用，停止操作')
        for row in rows:
            if row['hwnd']==craft['hwnd'] or not row.get('visible') or row.get('class_name')!='#32770':
                continue
            if row.get('parent')==0 or (row.get('owner') and row.get('parent')==row.get('owner')):
                raise Refusal('other_modal','发现额外可见顶层/owned对话框，停止操作')
        children=[r for r in rows if r.get('parent')==craft['hwnd']]
        for control_id in (3172,3173,3178):
            found=[r for r in children if r.get('control_id')==control_id]
            if len(found)!=1 or found[0].get('class_name','').casefold()!='button' or not found[0].get('visible') or not found[0].get('enabled'):
                raise Refusal('craft_signature_mismatch',f'工艺单直系按钮{control_id}缺失、歧义或不可用')
        ordinary=[r for r in children if r.get('class_name','').casefold() in ORDINARY_CLASSES]
        ids=[r.get('control_id') for r in ordinary if r.get('control_id',0)>0]
        if len(ids)!=len(set(ids)):
            raise Refusal('control_ambiguous','工艺单普通直系控件ID有歧义')
        identity['pds']=str(pds)
        self.remaining_timeout()
        return {'identity':identity,'main_window':main,'craft_window':craft,'windows':rows,'ordinary':ordinary}
    def recheck(self,context):
        fresh=self.context()
        if fresh['identity']!=context['identity'] or fresh['main_window']['hwnd']!=context['main_window']['hwnd'] or fresh['craft_window']['hwnd']!=context['craft_window']['hwnd'] or fresh['craft_window']['text']!=context['craft_window']['text']:
            raise Refusal('identity_changed','进程创建时间、研究文档或窗口身份在操作前改变')
        return fresh
    def common(self,context):
        return {'experimental':True,'identity':context['identity'],'command':self.args.command}
    def run(self):
        self.deadline=time.monotonic()+self.args.timeout_ms/1000
        context=self.context()
        result=self.common(context)
        if self.args.command=='save-cxc':
            return self.save_cxc(context)
        if self.args.command=='inspect':
            return dict(result,status='observed',main_window=context['main_window'],craft_window=context['craft_window'],windows=context['windows'])
        if self.args.command=='read-fields':
            fields=[]
            for row in context['ordinary']:
                state=self.backend.inspect_control(row['hwnd'],expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
                fields.append(dict(state,control_id=row['control_id'],visible=row['visible'],enabled=row['enabled']))
            # 整组回读后再次核对进程身份，避免混合两个运行实例的结果。
            self.recheck(context)
            return dict(result,status='observed',fields=fields,table_read=False)
        if self.args.command=='set-field':
            if self.args.control_id!=3155 or not re.fullmatch(r'[0-9]+',self.args.value) or not 1 <= int(self.args.value) <= 100000:
                raise Refusal('field_not_allowed','仅允许Edit3155起始针数，整数1..100000（实验上限）')
            context=self.recheck(context)
            found=[r for r in context['ordinary'] if r['control_id']==3155]
            if len(found)!=1 or found[0]['class_name'].casefold()!='edit' or not found[0]['visible'] or not found[0]['enabled']:
                raise Refusal('field_ambiguous','3155必须是唯一、可见且启用的直系Edit')
            hwnd=found[0]['hwnd']
            before=self.backend.get_text(hwnd,expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
            value=str(int(self.args.value))
            call=self.backend.set_text(hwnd,value,expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
            result.update(control_id=3155,field='起始针数',before=before,requested=value,call=call,table_written=False)
            if call['status']!='completed':
                return dict(result,status='unknown',after=None)
            try:
                after=self.backend.get_text(hwnd,expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
                self.recheck(context)
            except Exception as exc:
                return dict(result,status='unknown',after=None,readback_error=str(exc))
            return dict(result,status='field_readback' if after==value else 'readback_mismatch',after=after,persisted=None)
        raise Refusal('unsupported_command','未实现该命令')

    def save_phase_rows(self,context):
        identity=self.identity()
        if any(identity[key]!=context['identity'][key] for key in identity):
            raise Refusal('identity_changed','保存过程中进程实例改变')
        rows=self.backend.enumerate_windows(self.args.pid,timeout_ms=self.remaining_timeout())
        if any(row.get('pid')!=self.args.pid for row in rows):
            raise Refusal('window_pid_mismatch','保存过程窗口混入其他PID')
        by_hwnd={row['hwnd']:row for row in rows}
        main=by_hwnd.get(context['main_window']['hwnd'])
        craft=by_hwnd.get(context['craft_window']['hwnd'])
        if not main or main.get('text')!=context['main_window']['text'] or main.get('class_name')!=context['main_window']['class_name'] or not main.get('visible') or main.get('parent')!=0 or main.get('owner')!=0:
            raise Refusal('identity_changed','保存过程中主框架或PDS改变')
        if not craft or craft.get('class_name')!='#32770' or craft.get('owner')!=main['hwnd'] or craft.get('parent') not in (0,main['hwnd']) or not craft.get('visible'):
            raise Refusal('identity_changed','保存过程中工艺单身份改变')
        # 再核对实际创建时间，避免一次窗口快照跨越进程实例。
        if self.backend.get_process_creation_time(self.args.pid)!=context['identity']['creation_time']:
            raise Refusal('identity_changed','保存过程中进程创建时间改变')
        self.remaining_timeout()
        return rows,craft

    def save_dialog(self,rows,craft):
        owned=[row for row in rows if row.get('visible') and row.get('class_name')=='#32770'
               and row['hwnd']!=craft['hwnd']
               and (row.get('parent')==0 or (row.get('owner') and row.get('parent')==row.get('owner')))]
        matches=[row for row in owned if row.get('owner')==craft['hwnd'] and row.get('parent') in (0,craft['hwnd']) and row.get('text')=='另存为' and row.get('enabled')]
        if len(matches)>1 or len(owned)!=len(matches):
            raise Refusal('save_modal_ambiguous','另存为对话框不唯一，或存在额外模态窗口')
        return matches[0] if matches else None

    def save_controls(self,rows,dialog):
        by_hwnd={row['hwnd']:row for row in rows}
        def descendant(row):
            parent=row.get('parent')
            seen=set()
            while parent and parent not in seen:
                if parent==dialog['hwnd']:
                    return True
                seen.add(parent)
                parent=by_hwnd.get(parent,{}).get('parent')
            return False
        edits=[row for row in rows if descendant(row) and row.get('class_name','').casefold()=='edit'
               and row.get('control_id') in (1001,1148) and row.get('visible') and row.get('enabled')]
        buttons=[row for row in rows if row.get('parent')==dialog['hwnd'] and row.get('control_id')==1]
        if len(edits)!=1 or edits[0]['control_id']!=1001:
            raise Refusal('save_edit_ambiguous','仅支持唯一可见启用的另存为后代Edit1001')
        if len(buttons)!=1 or buttons[0].get('class_name','').casefold()!='button' or buttons[0].get('text')!='保存(&S)' or not buttons[0].get('visible') or not buttons[0].get('enabled'):
            raise Refusal('save_button_ambiguous','另存为直系Button1保存(&S)缺失或歧义')
        return edits[0],buttons[0]

    def save_cxc(self,context):
        output=new_cxc_path(self.args.file,self.workspace)
        context=self.recheck(context)
        result=dict(self.common(context),output=str(output),steps=[],reopened=None,table_read=False)
        stage='validated'
        try:
            save_button=next(row for row in context['ordinary'] if row['control_id']==3173)
            self.remaining_timeout()
            call=self.backend.post_message(context['craft_window']['hwnd'],0x111,3173,save_button['hwnd'],expected_pid=self.args.pid)
            stage='save_dialog_requested'
            result['steps'].append({'action':'request_save_dialog','message':0x111,'recipient_hwnd':context['craft_window']['hwnd'],'wparam':3173,'lparam':save_button['hwnd'],'call':call})
            if call.get('status')!='posted':
                raise RuntimeError('保存按钮消息未能投递')
            while True:
                rows,craft=self.save_phase_rows(context)
                dialog=self.save_dialog(rows,craft)
                if dialog:
                    break
                self.pause()
            edit,commit=self.save_controls(rows,dialog)
            call=self.backend.set_text(edit['hwnd'],str(output),expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
            result['steps'].append({'action':'set_output_path','call':call})
            if call.get('status')!='completed':
                raise RuntimeError('另存路径设置未确定完成')
            readback=self.backend.get_text(edit['hwnd'],expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
            if readback!=str(output):
                raise Refusal('save_path_readback_mismatch','另存完整路径回读不一致，未提交保存')
            rows,craft=self.save_phase_rows(context)
            if craft.get('text')!=context['craft_window']['text']:
                raise Refusal('save_craft_changed','提交前工艺单标题改变')
            fresh_dialog=self.save_dialog(rows,craft)
            if not fresh_dialog or fresh_dialog['hwnd']!=dialog['hwnd']:
                raise Refusal('save_modal_changed','提交前另存对话框改变')
            fresh_edit,fresh_commit=self.save_controls(rows,fresh_dialog)
            if (fresh_edit['hwnd'],fresh_commit['hwnd'])!=(edit['hwnd'],commit['hwnd']):
                raise Refusal('save_controls_changed','提交前另存控件改变')
            final_readback=self.backend.get_text(fresh_edit['hwnd'],expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
            if final_readback!=str(output):
                raise Refusal('save_path_readback_mismatch','刷新后完整路径回读改变，未提交保存')
            # 不预建目标，以免触发覆盖确认；紧邻提交前再次拒绝已存在目标。
            if new_cxc_path(str(output),self.workspace)!=output:
                raise Refusal('save_path_changed','提交前输出父路径改变')
            self.remaining_timeout()
            call=self.backend.post_message(fresh_dialog['hwnd'],0x111,1,fresh_commit['hwnd'],expected_pid=self.args.pid)
            stage='save_submitted'
            result['steps'].append({'action':'submit_save','message':0x111,'recipient_hwnd':fresh_dialog['hwnd'],'wparam':1,'lparam':fresh_commit['hwnd'],'call':call})
            if call.get('status')!='posted':
                raise RuntimeError('另存提交未能确定投递')
            while True:
                rows,craft=self.save_phase_rows(context)
                pending=self.save_dialog(rows,craft)
                if pending and pending['hwnd']!=dialog['hwnd']:
                    raise Refusal('save_modal_changed','保存后出现不同另存窗口')
                if pending is None and craft.get('enabled') and output.is_file():
                    break
                self.pause()
            fresh=self.context()
            if fresh['identity']!=context['identity'] or fresh['craft_window']['hwnd']!=context['craft_window']['hwnd']:
                raise Refusal('identity_changed','文件出现后研究身份改变')
            _,evidence=preflight_cxc(str(output),self.workspace)
            fields=[]
            for row in fresh['ordinary']:
                state=self.backend.inspect_control(row['hwnd'],expected_pid=self.args.pid,timeout_ms=self.remaining_timeout())
                fields.append(dict(state,control_id=row['control_id'],visible=row['visible'],enabled=row['enabled']))
            self.recheck(fresh)
            self.remaining_timeout()
            return dict(result,status='file_observed',stage='file_and_fields_observed',file=evidence,fields=fields)
        except Exception as exc:
            return dict(result,status='unknown',stage=stage,error={'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)})

def parser():
    p=JsonArgumentParser(description='恒强原生接口实验：不声明生产、编译、表格或完整格式支持')
    p.add_argument('--workspace',required=True,help='明确的研究副本目录完整路径')
    p.add_argument('--pid',required=True,type=int)
    p.add_argument('--exe',required=True,help='固定研究映像完整路径')
    p.add_argument('--timeout-ms',type=int,default=10000)
    commands=p.add_subparsers(dest='command',required=True,parser_class=JsonArgumentParser)
    commands.add_parser('inspect')
    commands.add_parser('read-fields')
    field=commands.add_parser('set-field')
    field.add_argument('--control-id',type=int,required=True)
    field.add_argument('--value',required=True)
    save=commands.add_parser('save-cxc',help='通过已观察的另存为对话框保存到workspace内不存在的新.CXC')
    save.add_argument('--file',required=True)
    return p

def main(argv=None, *, backend=None, stdout=None):
    output=stdout if stdout is not None else sys.stdout
    if stdout is None and hasattr(output,'reconfigure'):
        output.reconfigure(encoding='utf-8')
    args=None
    try:
        args=parser().parse_args(argv)
        if not 1 <= args.timeout_ms <= 60000:
            raise Refusal('invalid_timeout','timeout-ms必须在1..60000')
        result=Controller(args,backend if backend is not None else NativeBackend()).run()
        code=0 if result['status'] in ('observed','field_readback','file_observed') else 3
    except Refusal as exc:
        result={'experimental':True,'status':'refused','error':{'code':exc.code,'message':str(exc)}}
        code=2
    except Exception as exc:
        result={'experimental':True,'status':'unknown' if args and args.command=='save-cxc' else 'error','error':{'type':type(exc).__name__,'message':str(exc)}}
        code=3
    print(json.dumps(result,ensure_ascii=False,sort_keys=True),file=output,flush=True)
    return code

if __name__=='__main__':
    raise SystemExit(main())
