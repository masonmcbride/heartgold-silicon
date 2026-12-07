"""National Park Hoothoot HP farming, exposed as `teach hp` by hg_teach.

Record two things using normal play:
  teach hp record farm   -- walk one grass strip, then pause; teach hp save
  teach hp record heal   -- from that endpoint, visit and use Nurse Joy,
                            walk back to the endpoint, pause; teach hp save
  teach hp               -- repeat DragonBreath battles and healing to 252 HP EVs

The healing script breakpoint marks the nurse tile/facing automatically. Map
warps are recorded in each direction; no guessed inverse warp coordinates.
Only controller/menu input is automated. Pokemon data and saves are never edited.
"""
import json
import traceback

H = None
HP_ROUTE_NAME = 'teach_hoothoot_hp_routes.json'
EV_KEYS = ('HP_EV','ATK_EV','DEF_EV','SPEED_EV','SPATK_EV','SPDEF_EV')
DIRECTIONS = {(1,0):16,(-1,0):32,(0,-1):64,(0,1):128}
FACING = {0:64,1:128,2:32,3:16}  # original DIR_NORTH/SOUTH/WEST/EAST


class HoothootHP:
    ev_key = 'HP_EV'
    label = 'HP'
    goal = 252
    species = frozenset({163})

    @staticmethod
    def gain(d):
        item=d['HELD_ITEM']
        if item in range(289,294):
            raise RuntimeError('Remove the non-HP Power item before HP training')
        base=5 if item==294 else 1  # Hoothoot 1 HP + Power Weight 4
        return base*(2 if item==215 else 1)*(2 if d['POKERUS'] else 1)

    @staticmethod
    def attack_slot(d):
        return next((i-1 for i in range(1,5)
            if d.get(f'MOVE{i}')==225 and d.get(f'MOVE{i}_PP',0)>0),None)

    @staticmethod
    def validate_mon(d):
        if d['SPECIES']!=487:
            raise RuntimeError('Giratina must lead the party')
        if not any(d.get(f'MOVE{i}')==225 for i in range(1,5)):
            raise RuntimeError('Giratina needs DragonBreath in one of its move slots')
        HoothootHP.gain(d)

    @staticmethod
    def need_heal(d):
        pp=max((d.get(f'MOVE{i}_PP',0) for i in range(1,5)
            if d.get(f'MOVE{i}')==225),default=0)
        return not d['MAX_HP'] or d['HP']*4<d['MAX_HP']*3 or bool(d['STATUS']) or pp<3

    @staticmethod
    def verify_evs(before,after,expected):
        delta=tuple(b-a for a,b in zip(before,after))
        if len(before)!=6 or len(after)!=6 or delta[0] not in (0,expected) or any(delta[1:]):
            raise RuntimeError('Unexpected EV change after battle: '+str(delta))

    @staticmethod
    def validate_routes(routes):
        validate_bundle(routes)
        if any(r['p'][0]!=96 for r in routes['farm']):
            raise RuntimeError('Record the farming strip in National Park (map 96), outside the Bug-Catching Contest')


def validate_path(rows,name):
    if not isinstance(rows,list) or len(rows)<2:
        raise RuntimeError(f'{name}: record at least two different tiles')
    seen=set()
    for i,row in enumerate(rows):
        p=row.get('p') if isinstance(row,dict) else None
        if not isinstance(p,(tuple,list)) or len(p)!=3 or any(type(x) is not int or x<0 for x in p):
            raise RuntimeError(f'{name}: invalid map/X/Z coordinate at row {i}')
        if tuple(p) in seen:
            raise RuntimeError(f'{name}: walk a simple path; do not double back within one leg')
        seen.add(tuple(p))
        if i==len(rows)-1:
            if row.get('key')!=0:raise RuntimeError(f'{name}: final tile must release movement')
            continue
        q=rows[i+1].get('p')
        if not isinstance(q,(tuple,list)) or len(q)!=3 or any(type(x) is not int for x in q):
            raise RuntimeError(f'{name}: invalid next coordinate at row {i}')
        if row.get('key') not in DIRECTIONS.values():
            raise RuntimeError(f'{name}: missing departure direction at row {i}')
        if p[0]==q[0] and DIRECTIONS.get((q[1]-p[1],q[2]-p[2]))!=row['key']:
            raise RuntimeError(f'{name}: nonadjacent tiles or wrong direction at row {i}')


def validate_bundle(routes):
    for name in ('farm','heal','return'):
        if name not in routes:raise RuntimeError('Record the farming strip and healing round trip first')
        validate_path(routes[name],name)
    if routes['farm'][-1]['p']!=routes['heal'][0]['p'] or routes['farm'][-1]['p']!=routes['return'][-1]['p']:
        raise RuntimeError('The healing trip must start and end at the farming strip endpoint')
    if routes['heal'][-1]['p']!=routes['return'][0]['p']:
        raise RuntimeError('Healing and return legs do not meet at Nurse Joy')


def split_healing_trip(rows,nurse):
    if type(nurse) is not int or not 0<nurse<len(rows)-1:
        raise RuntimeError('Use Nurse Joy once, then return to the farming endpoint before saving')
    outward=[dict(p=list(r['p']),key=r['key']) for r in rows[:nurse+1]]
    inward=[dict(p=list(r['p']),key=r['key']) for r in rows[nurse:]]
    outward[-1]['key']=inward[-1]['key']=0
    validate_path(outward,'heal');validate_path(inward,'return')
    if outward[0]['p']!=inward[-1]['p']:
        raise RuntimeError('Return to the same farming tile where the healing recording began')
    return outward,inward


def config_path():return H.T.ROOT/'local-runtime'/HP_ROUTE_NAME


def read_config():
    path=config_path()
    if not path.exists():return {'version':1,'routes':{}}
    data=json.loads(path.read_text())
    if data.get('version')!=1 or not isinstance(data.get('routes'),dict):
        raise RuntimeError('Unknown HP route format')
    return data


def write_config(data):
    path=config_path();path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data,indent=2)+'\n');temporary.replace(path)


def hp_record_field(f,bp,internal):
    # Reuse the verified native coordinate reader and actual departure keys.
    return H.record_field(f,bp,internal)


def hp_probe_field(f,bp,internal):
    try:
        H.probe(H.cb_target(f))
        H.T.report('HP coordinate reader verified. Use teach hp record farm.')
    except Exception:
        H.T.report(traceback.format_exc())
    finally:
        H.T.clear(H.cb_target(f),True);H.S.update(mode=None,mask=0)
    return True


def hp_record_nurse(f,bp,internal):
    try:
        if H.S.get('mode')!='record' or H.S.get('name')!='hp_heal':return False
        if 'hp_nurse' in H.S:raise RuntimeError('Heal only once during the recorded round trip')
        rows=H.S['rows']
        if not rows:raise RuntimeError('No path recorded before healing')
        t=H.cb_target(f);fs=H.S['verified'][1]
        if list(H.raw_position(t,fs)[3])!=rows[-1]['p']:
            raise RuntimeError('Healing tile does not match the last recorded field position')
        avatar=H.getter(t,'FieldSystem_GetPlayerAvatar',fs)
        facing=H.getter(t,'PlayerAvatar_GetFacingDirection',avatar,'unsigned int')
        if facing not in FACING:raise RuntimeError('Unknown player facing at Nurse Joy')
        H.S.update(hp_nurse=len(rows)-1,hp_nurse_facing=FACING[facing])
        H.log('Healing recorded. Walk back to the farming endpoint, pause, then teach hp save.')
        return False
    except Exception:
        H.S['bad']=True
        return H.stop(f,traceback.format_exc())


def record(t,kind):
    if not H.S.get('verified') or H.S['verified'][0]!=t.GetProcess().GetProcessID():
        raise RuntimeError('Stop at FieldInput_Update and run teach hp probe first')
    config=read_config()
    if kind=='heal' and 'farm' not in config['routes']:
        raise RuntimeError('Record and save the farming strip first')
    fs=H.S['verified'][1];p=list(H.raw_position(t,fs)[3])
    if kind=='farm' and p[0]!=96:raise RuntimeError('Start farming recording inside National Park (map 96)')
    if kind=='heal' and p!=config['routes']['farm'][-1]['p']:
        raise RuntimeError('Start the healing trip at the endpoint where you saved the farming strip')
    H.T.clear(t,True);H.AUTO['running']=False
    H.S.update(mode='record',name='hp_'+kind,rows=[{'p':p,'key':0}],last_key=0,bad=False,mask=0)
    H.S.pop('hp_nurse',None);H.S.pop('hp_nurse_facing',None)
    try:
        H.add(t,'FieldInput_Update',hp_record_field)
        if kind=='heal':H.add(t,'ScrCmd_HealParty',hp_record_nurse)
    except Exception:
        H.T.clear(t,True);H.S['mode']=None;raise


def save(t):
    if H.S.get('mode')!='record' or H.S.get('name') not in ('hp_farm','hp_heal') or H.S.get('bad'):
        raise RuntimeError('No valid HP route recording to save')
    config=read_config();routes=config['routes'];rows=H.S['rows'];kind=H.S['name']
    if kind=='hp_farm':
        validate_path(rows,'farm')
        if any(r['p'][0]!=96 for r in rows):raise RuntimeError('Farm path must stay in National Park')
        routes['farm']=[dict(p=list(r['p']),key=r['key']) for r in rows]
        # Re-recording farm invalidates a healing trip with a different anchor.
        if routes.get('heal') and routes['heal'][0]['p']!=rows[-1]['p']:
            routes.pop('heal',None);routes.pop('return',None);config.pop('heal_facing',None)
    else:
        heal,back=split_healing_trip(rows,H.S.get('hp_nurse'))
        routes.update(heal=heal,**{'return':back});validate_bundle(routes)
        config['heal_facing']=H.S['hp_nurse_facing']
    write_config(config);H.T.clear(t,True);H.S.update(mode=None,mask=0)
    H.T.report(f'Saved {"farming strip" if kind=="hp_farm" else "healing round trip"}: {len(rows)} tiles\n{config_path()}')


def command_hp(controller,debugger,command,result,internal):
    global H
    H=controller
    for callback in (hp_record_field,hp_record_nurse,hp_probe_field):setattr(H,callback.__name__,callback)
    H.T.NAMES[163]='Hoothoot'
    try:
        t=H.T.target(debugger);args=command.split();cmd=args[0] if args else 'run'
        if cmd=='stop':
            H.AUTO['running']=False;H.T.clear(t,True);H.S.update(mode=None,mask=0)
            H.T.report('HP recording/training stopped.');return
        if (H.AUTO.get('running') or H.S.get('mode') in ('record','hp_probe')) and H.S.get('route_path',H.PATH)!=config_path():
            raise RuntimeError('Stop the current teach session before switching to HP training')
        H.S['route_path']=config_path()
        if cmd=='probe':
            if H.AUTO.get('running') or H.S.get('mode') in ('record','hp_probe'):raise RuntimeError('Stop recording/training before probing')
            H.T.clear(t,True);H.S.update(mode='hp_probe',mask=0)
            try:H.add(t,'FieldInput_Update',hp_probe_field)
            except Exception:H.S['mode']=None;H.T.clear(t,True);raise
            H.T.report('Continuing to the next field-input entry to verify native coordinates.')
            debugger.HandleCommand('continue');return
        if cmd=='save':save(t);return
        if cmd=='routes':H.T.report(json.dumps(read_config(),indent=2));return
        if cmd=='status':
            d=H.auto_snapshot(t) if H.AUTO.get('policy') else H.T.snapshot(t)
            H.T.report(H.desc(d)+f'\nHP target: 252; Hoothoot only; routes: {config_path()}');return
        if H.AUTO.get('running') or H.S.get('mode') in ('record','hp_probe'):
            raise RuntimeError('Use teach hp stop or teach hp save before starting another session')
        if cmd=='record' and len(args)==2 and args[1] in ('farm','heal'):
            record(t,args[1])
            H.T.report('Recording '+('one pass along the farming strip' if args[1]=='farm' else 'farm → Nurse Joy (heal once) → farm')+'. Pause at the endpoint, then teach hp save.')
            debugger.HandleCommand('continue');return
        if cmd not in ('run','auto') or len(args)>1:
            raise RuntimeError('teach hp [probe|record farm|record heal|save|routes|status|stop]')
        if H.T.frame(t).GetPC() in (H.T.address(t,'Battle_LaunchApp'),H.T.address(t,'Battle_Exit')):
            raise RuntimeError('Start HP training on the field, outside battle')
        config=read_config();HoothootHP.validate_routes(config['routes'])
        if config.get('heal_facing') not in FACING.values():raise RuntimeError('Record a healing round trip to capture Nurse Joy facing')
        H.auto_start(t,policy=HoothootHP(),route_path=config_path(),heal_facing=config['heal_facing'])
        H.T.report('HP farming armed: Giratina uses DragonBreath on Hoothoot, heals and returns automatically, stops at 252 HP EVs. teach hp stop pauses it.')
        debugger.HandleCommand('continue')
    except Exception:
        H.T.report(traceback.format_exc())
