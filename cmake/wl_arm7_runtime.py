"""Build the executable original ARM7 image with original OS service owners."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'compiler/guest32'),str(ROOT/'cmake')]
from wl_arm7_image import lower_image, PREFIX
from runtime_contracts import dispatcher
from native_data_ir import parse,raw_layout

SERVICES=('OS_thread.c','OS_message.c','OS_mutex.c','OS_alloc.c',
          'to90_arm7_alarm_prefix.c','OS_valarm.c','OS_tick.c','OS_timer.c',
          'OS_interrupt.c','OS_irqTable.c','OS_irqHandler.c','os_alarm_handler.c',
          'os_terminate.c','math_count_population.c')

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for name in ('build','llvm-bin','lowerer'):p.add_argument('--'+name,type=Path,required=True)
 a=p.parse_args();build=a.build.resolve();llvm=a.llvm_bin.resolve();game=ROOT/'upstream/pokeheartgold'
 parent=build/'wl-arm7-guest32';out=parent/'runtime';out.mkdir(exist_ok=True)
 raw,labels,_=raw_layout(parse(game/'sub/asm/wireless_rodata.s'))
 masks={}
 def table(name,count):
  section,offset=labels[name];data=raw[section][offset:offset+4*count]
  return [(int.from_bytes(data[i:i+2],'little'),int.from_bytes(data[i+2:i+4],'little')) for i in range(0,len(data),4)]
 for offset,_ in table('macInitRegs',25):masks[offset]=0xffff
 section,offset=labels['macTxRxRegAdrs']
 for i in range(16):masks[int.from_bytes(raw[section][offset+2*i:offset+2*i+2],'little')]=0xffff
 for offset,mask in table('test_reg',27):masks[offset]=mask
 (out/'hw_masks.h').write_text('/* Original MAC init/test writable masks. */\nstatic const uint16_t hg_arm7_reg_mask[0x800]={\n'+''.join(f'[{o//2}]=0x{m:04x},\n' for o,m in sorted(masks.items()))+'};\n')
 evidence=json.loads((parent/'evidence.json').read_text())
 assert evidence['passed']==evidence['members']==85
 members=evidence['results'][:]
 flags=members[0]['command'][1:];flags=flags[:flags.index('-iquote')]
 flags+=['-fdeclspec']
 commands=[]
 def run(cmd):
  r=subprocess.run(list(map(str,cmd)),capture_output=True,text=True)
  commands.append(dict(command=list(map(str,cmd)),status=r.returncode,stdout=r.stdout,stderr=r.stderr))
  (out/'build-commands.json').write_text(json.dumps(commands,indent=2)+'\n')
  if r.returncode:raise RuntimeError(r.stdout+r.stderr)
  return r.stdout
 # These are declaration corrections only. Guest structure definitions stay
 # byte-for-byte original, including the ARM7 context without ARM9 CP state.
 thread=(game/'sub/lib/src/OS_thread.c').read_text()
 private=set(re.findall(r'\bstatic\s+(?:inline\s+)?[\w *]+?\b(\w+)\s*\(',thread))
 vfs=[]
 for rel in ('lib/include/nitro/os/thread.h','lib/include/nitro/os/context.h'):
  source=game/rel;text=source.read_text()
  if rel.endswith('/thread.h'):
   text='\n'.join(line for line in text.splitlines() if not any(re.search(r'\b'+n+r'\(',line) and line.endswith(';') for n in private))+'\n'
  else:
   text=text.replace('BOOL OS_SaveContext(register OSContext *context);','__attribute__((returns_twice)) BOOL OS_SaveContext(register OSContext *context);')
   text=text.replace('void OS_LoadContext(register OSContext *context);','__attribute__((noreturn)) void OS_LoadContext(register OSContext *context);')
  target=out/Path(rel).name;target.write_text(text)
  vfs.append(dict(type='file',name=str(source),**{'external-contents':str(target),'use-external-name':False}))
 overlay=out/'headers.json';overlay.write_text(json.dumps(dict(version=0,roots=vfs)))
 stack=re.search(r'\bStackSize\s+(\d+)\s+(\d+)',(game/'sub/ichneumon_sub.lsf').read_text())
 assert stack
 sys_stack,irq_stack=map(int,stack.groups())
 for name in SERVICES:
  source=game/'sub/lib/src'/name;text=source.read_text()
  text=text.replace('(s32)SDK_SYS_STACKSIZE',f'(s32){sys_stack}').replace('(s32)SDK_IRQ_STACKSIZE',f'(s32){irq_stack}')
  if name=='OS_irqHandler.c':
   # CPU exception entry/switching belongs to the existing continuation engine.
   # Retain the original C wait protocol and queue allocation, not a new queue.
   for symbol in ('OS_IrqHandler','OS_IrqHandler_ThreadSwitch'):
    match=re.search(r'asm void '+symbol+r'\([^;{]*\)\s*\{',text)
    if match:
     end=match.end();depth=1
     while depth:depth+=(text[end]=='{')-(text[end]=='}');end+=1
     text=text[:match.start()]+text[match.start():match.end()-1].replace('asm ','')+';'+text[end:]
   text=text.replace('asm void OS_IrqHandler_ThreadSwitch(void);','void OS_IrqHandler_ThreadSwitch(void);')
  if name=='os_alarm_handler.c':
   pattern=r'asm void OSi_AlarmHandler\(void \*arg\)\s*\{\s*stmfd sp!, \{r0, lr\}\s*bl OSi_ArrangeTimer\s*ldmfd sp!, \{r0, lr\}\s*bx lr\s*\}'
   text,count=re.subn(pattern,'void OSi_AlarmHandler(void *arg) { OSi_ArrangeTimer(); }',text)
   if count!=1:raise ValueError('original alarm exception veneer changed')
  generated=out/('source-'+name);generated.write_text('#line 1 '+json.dumps(str(source))+'\n'+text)
  ir=out/(source.stem+'.ll')
  command=[llvm/'clang',*flags,'-ivfsoverlay',overlay,'-iquote',source.parent,generated,'-o',ir]
  run(command)
  description=out/(source.stem+'.frontend.json')
  run([a.lowerer,ir,out/'unused.ll','--diagnose',description])
  module=ir.read_text()
  # The existing lowerer coalesces external header inline definitions by
  # source ownership. Preserve that same ownership when linking ARM7 IR first.
  for f in json.loads(description.read_text())['functions']:
   if f['definition'] and not f['local'] and Path(f.get('origin','')).suffix=='.h':
    pattern=r'(?m)^define (?!linkonce_odr)([^\n]*@'+re.escape(f['name'])+r'\()'
    module=re.sub(pattern,r'define linkonce_odr \1',module)
  ir.write_text(module)
  members.append(dict(member=name,command=list(map(str,command)),veneers=[],sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
 for r in evidence['results']:
  target=out/(Path(r['member']).stem+'.ll')
  if not target.exists():target.symlink_to(parent/target.name)
 boot=ROOT/'hardware_drivers/wireless/arm7/boot.c';ir=out/'boot.ll'
 cmd=[llvm/'clang',*flags,'-ivfsoverlay',overlay,'-iquote',game/'sub/lib/src',boot,'-o',ir]
 run(cmd);members.append(dict(member='boot.c',command=list(map(str,cmd)),veneers=[],sha256=hashlib.sha256(boot.read_bytes()).hexdigest()))
 lower_image(game,out,llvm,a.lowerer.resolve(),members,private_storage=True)
 codes=json.loads((out/'catalog.json').read_text())['codes']
 text,_=dispatcher(codes,{f['key'] for f in codes if f['definition']})
 initializers=re.findall(r'^define void @('+PREFIX+r'initialize_\d+)\(', (out/'lowered.ll').read_text(),re.M)
 text+='\n'+''.join('extern void '+n+'(void*);\n' for n in initializers)
 text+='void HG_Arm7InitializeGlobals(void *ram){'+''.join(n+'(ram);' for n in initializers)+'}\n'
 (out/'dispatch.c').write_text(text)
 # Aliases are executable branches to existing guest ABI implementations, not
 # declaration-only providers. Original veneers with available C bodies were
 # already emitted by lower_image with checked ARM32 signatures.
 defs={f['name'] for f in codes if f['definition']}
 mapping=json.loads((ROOT/'hardware_drivers/wireless/arm7/providers.json').read_text())
 assembly=['.text','.p2align 2']
 aliases={name:target for name,target in mapping.items() if name not in defs}
 for f in codes:
  if not f['definition'] and f['name'] in ('OS_InitContext','OS_SaveContext','OS_LoadContext','OS_DisableInterrupts','OS_RestoreInterrupts','OS_GetProcMode','MIi_CpuCopy32','MIi_CpuClearFast','MI_CpuCopy8','MI_CpuFill8'):
   aliases[f['name']]=f['name']
 for name,target in aliases.items():
  native=('guest32_'+target if target.startswith(('MIi_','MI_Cpu','OS_')) and target in (
    'MIi_CpuClear16','MIi_CpuClear32','MIi_CpuClearFast','MIi_CpuCopy16','MIi_CpuCopy32','MI_CpuCopy8','MI_CpuFill8',
    'OS_InitContext','OS_SaveContext','OS_LoadContext','OS_DisableInterrupts','OS_RestoreInterrupts','OS_GetProcMode')
    else PREFIX+target)
  if PREFIX+name==native:continue
  assembly+=['.globl _'+PREFIX+name,'_'+PREFIX+name+':','    b _'+native]
 (out/'aliases.S').write_text('\n'.join(assembly)+'\n')
 print('Original ARM7 OS services compiled and linked; runtime artifacts:',out,flush=True)

if __name__=='__main__':main()
