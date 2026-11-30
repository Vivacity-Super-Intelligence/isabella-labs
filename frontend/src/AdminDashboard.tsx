import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowUpRight, ArrowClockwise, Code, Cube, Play, Pause, TerminalWindow } from '@phosphor-icons/react';
import { explainFailure } from './physicsOutcome';
import { readAPIResponse } from './apiResponse';
import type { Dict, Evaluation, RobotFrame } from './domain';
import './adminDashboard.css';

const Workcell=lazy(()=>import('./RobotView'));
type Forecast={hours:number;runs:number;rate_percent:number;interval_minutes:number;running_since:number|null;projected_hours:number};
type Usage={measured_runs:number;physics_compute_hours:number;coverage_since_unix_s:number|null;coverage_scope:string;forecast:Forecast};
type Sample={id:string;evaluation:Evaluation;steps:number;frames:RobotFrame[]};
type Preview={engine:string;seed:number;model_hash:string;config:Dict;cases:Sample[]};
type Panel='desktop'|'python'|'cli';
const format=new Intl.NumberFormat(undefined,{maximumFractionDigits:5});
const empty={hours:'0',runs:'0',rate_percent:'0',interval_minutes:'60'};
const forecastFields=(forecast:Forecast)=>({
  hours:String(forecast.hours),runs:String(forecast.runs),
  rate_percent:String(forecast.rate_percent),interval_minutes:String(forecast.interval_minutes)
});
const errorText=(error:unknown)=>error instanceof Error?error.message:'The request could not be completed.';
const paths={usage:'/usage',preview:'/harness-preview',login:'/login',logout:'/logout'};
async function request<T>(path:string,body?:object,method='GET'):Promise<T>{
  const response=await fetch('/runtime/v1/admin'+path,{method,credentials:'same-origin',
    cache:'no-store',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
  if(response.status===204)return undefined as T;
  return await readAPIResponse(response) as T;
}
const pythonExample='from vivacity import Harness\n\nharness = Harness.connect()\nworld = harness.load_world("panda-workcell")\nrun = harness.run(world, task="pick_place")\nrun.inspect_failures()\nharness.compare(run, baseline="retain-grip")';
const cliExample='vivacity world open panda-workcell\nvivacity run start --task pick_place\nvivacity run list\nvivacity run inspect <run-id> --failures\nvivacity run compare <run-id> <baseline-id>';

function HarnessPreview(){
  const [panel,setPanel]=useState<Panel>('desktop');
  const [preview,setPreview]=useState<Preview|null>(null);
  const [error,setError]=useState('');
  const [attempt,setAttempt]=useState(0);
  const [run,setRun]=useState(0);
  const [position,setPosition]=useState(0);
  const [playing,setPlaying]=useState(false);
  const [compare,setCompare]=useState(false);
  const [copy,setCopy]=useState('');
  const cursor=useRef(0);
  const sample=preview?.cases[run];
  const frameCount=sample?.frames.length??0;
  useEffect(()=>{
    let active=true;
    request<Preview>(paths.preview).then(result=>{if(active)setPreview(result);})
      .catch(reason=>{if(active)setError(errorText(reason));});
    return()=>{active=false;};
  },[attempt]);
  useEffect(()=>{
    if(!playing||!sample||panel!=='desktop')return;
    const start=performance.now();
    const origin=sample.frames[position].time;
    const timer=window.setInterval(()=>{
      const timestamp=origin+(performance.now()-start)/1000;
      const next=sample.frames.findIndex(frame=>frame.time>timestamp);
      setPosition(next<0?sample.frames.length-1:Math.max(0,next-1));
      if(next<0)setPlaying(false);
    },50);
    return()=>window.clearInterval(timer);
    // The recorded origin is sampled once when playback starts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[playing,sample,panel]);
  function select(next:number){
    setPlaying(false);setPosition(0);setRun(next);
  }
  const example=panel==='python'?pythonExample:cliExample;
  return <section className="v-admin-harness" aria-labelledby="harness-title">
    <header className="v-admin-section-title">
      <div><p className="v-admin-kicker">PRODUCT PREVIEW</p><h2 id="harness-title">The Vivacity Harness</h2>
      <p>Set up a robot, run an experiment, and inspect what happened from a visual workspace or code.</p></div>
      <a href="/workspace" className="v-admin-link">Open live workspace <ArrowUpRight aria-hidden size={15}/></a>
    </header>
    <div className="v-admin-switch" aria-label="Harness interface">
      <button type="button" aria-pressed={panel==='desktop'} onClick={()=>{setPanel('desktop');setCopy('');}}><Cube aria-hidden/> Desktop</button>
      <button type="button" aria-pressed={panel==='python'} onClick={()=>{setPlaying(false);setPanel('python');setCopy('');}}><Code aria-hidden/> Python SDK</button>
      <button type="button" aria-pressed={panel==='cli'} onClick={()=>{setPlaying(false);setPanel('cli');setCopy('');}}><TerminalWindow aria-hidden/> CLI</button>
    </div>
    {panel==='desktop'?<>
      {error?<div className="v-admin-inline-error"><p role="alert">{error}</p><button type="button" onClick={()=>{setError('');setAttempt(a=>a+1);}}>Retry preview</button></div>:
      preview&&sample?<div className="v-admin-preview">
        <div className="v-admin-scene">
          <div className="v-admin-scene-caption"><span>FRANKA PANDA / PICK &amp; PLACE</span><span>{preview.engine} · recorded</span></div>
          <Suspense fallback={<p role="status">Loading robot geometry…</p>}>
            <Workcell config={preview.config} frames={[sample.frames[position]]} cursor={cursor}
              renderTime={sample.frames[position].time} replaying={false} playing={false}/>
          </Suspense>
          <div className="v-admin-playback">
            <button type="button" aria-label={playing?'Pause recorded run':'Play recorded run'} onClick={()=>{
              if(!playing&&position>=frameCount-1)setPosition(0);setPlaying(!playing);
            }}>{playing?<Pause aria-hidden/>:<Play aria-hidden/>}</button>
            <input type="range" aria-label="Recorded frame" min={0} max={frameCount-1} value={position}
              onChange={event=>{setPlaying(false);setPosition(Number(event.target.value));}}/>
            <output>{sample.frames[position].time.toFixed(2)} s</output>
          </div>
        </div>
        <div className="v-admin-inspect">
          <h3>Recorded experiment</h3>
          <label>Gripper setup<select value={run} onChange={event=>select(Number(event.target.value))}>
            <option value={0}>Hold through transport</option><option value={1}>Release during transport</option>
          </select></label>
          <div className={sample.evaluation.success?'v-admin-pass':'v-admin-fail'}>{sample.evaluation.success?'PASS · Placement verified':'FAIL · Object dropped'}</div>
          <p>{sample.evaluation.success?'The object reached the destination and settled on the table.':explainFailure(sample.evaluation)}</p>
          <dl><div><dt>Physics steps</dt><dd>{format.format(sample.steps)}</dd></div><div><dt>Placement error</dt><dd>{sample.evaluation.goal_error_m==null?'Unavailable':format.format(sample.evaluation.goal_error_m*1000)+' mm'}</dd></div></dl>
          <button type="button" aria-expanded={compare} onClick={()=>setCompare(value=>!value)}>{compare?'Hide comparison':'Compare both runs'}</button>
          {compare&&<dl className="v-admin-comparison">{preview.cases.map((item,index)=><div key={item.id}><dt>{index?'Early release':'Retained grip'}</dt><dd>{item.evaluation.success?'Passed':'Failed'} · {format.format(item.steps)} steps</dd></div>)}</dl>}
        </div>
      </div>:<p role="status">Loading recorded MuJoCo runs…</p>}
    </>:<div className="v-admin-code">
      <div><strong>{panel==='python'?'Control from Python':'Control from the terminal'}</strong><span>Proposed interface</span></div>
      <pre><code>{example}</code></pre>
      <button type="button" onClick={()=>{void navigator.clipboard.writeText(example).then(()=>setCopy('Copied')).catch(()=>setCopy('Copy unavailable. Select the example and copy it.'));}}>Copy example</button>
      <p role="status">{copy}</p>
      {panel==='python'&&<a className="v-admin-link" href="/workspace">Open workspace for Python export <ArrowUpRight aria-hidden size={14}/></a>}
    </div>}
    <p className="v-admin-direction"><span>PRODUCT DIRECTION</span> Autonomous parameter sweeps across millions of experiments, with failures linked to their measured evidence.</p>
  </section>;
}

export default function AdminDashboard(){
  const [usage,setUsage]=useState<Usage|null>(null);
  const [ready,setReady]=useState(false);
  const [busy,setBusy]=useState(false);
  const [password,setPassword]=useState('');
  const [error,setError]=useState('');
  const [note,setNote]=useState('');
  const [values,setValues]=useState(empty);
  function apply(next:Usage){
    setUsage(next);setValues(forecastFields(next.forecast));
  }
  useEffect(()=>{
    document.title='Operator dashboard · Vivacity';
    let mounted=true;
    request<Usage>(paths.usage).then(value=>{if(mounted)apply(value);})
      .catch(reason=>{if(mounted&&reason?.status!==401)setError(errorText(reason));})
      .finally(()=>{if(mounted)setReady(true);});
    return()=>{mounted=false;};
  },[]);
  useEffect(()=>{
    if(usage?.forecast.running_since==null)return;
    const timer=window.setInterval(()=>{
      request<Usage>(paths.usage).then(setUsage).catch(reason=>{
        if(reason?.status===401)setUsage(null);
        setError(errorText(reason));
      });
    },15000);
    return()=>window.clearInterval(timer);
  },[usage?.forecast.running_since]);
  async function perform(action:()=>Promise<void>){
    setBusy(true);setError('');setNote('');
    try{await action();}catch(reason){
      if((reason as {status?:number})?.status===401)setUsage(null);
      setError(errorText(reason));
    }finally{setBusy(false);}
  }
  function signIn(event:FormEvent){
    event.preventDefault();
    void perform(async()=>{
      await request<void>(paths.login,{password},'POST');
      setPassword('');
      apply(await request<Usage>(paths.usage));
    });
  }
  function edit(operation:'save'|'start'|'pause'|'reset'){
    void perform(async()=>{
      if((operation==='save'||operation==='start')&&Object.values(values).some(value=>!value.trim())){
        setError('Enter hours, runs and a growth rate.');return;
      }
      const data=operation==='save'||operation==='start'?Object.fromEntries(Object.entries(values).map(([key,value])=>[key,Number(value)])):undefined;
      apply(await request<Usage>('/forecast/'+operation,data,'PUT'));
      setNote({save:'Forecast saved.',start:'Forecast growth started.',pause:'Forecast growth paused.',reset:'Forecast reset to measured usage.'}[operation]);
    });
  }
  return <main className="v-admin">
    <header className="v-admin-masthead"><a href="/" className="v-admin-wordmark" aria-label="Vivacity home">VIVACITY</a>
      <span>OPERATIONS / PRIVATE</span>
      {usage&&<button type="button" disabled={busy} onClick={()=>{void perform(async()=>{await request(paths.logout,undefined,'POST');setUsage(null);});}}>Sign out</button>}
    </header>
    {!ready?<p role="status" className="v-admin-loading">Checking dashboard access…</p>:!usage?
      <section className="v-admin-login"><p className="v-admin-kicker">RESTRICTED ACCESS</p><h1>Operator console</h1>
        <form onSubmit={signIn}><label>Dashboard password<input type="password" autoComplete="current-password" required maxLength={512}
          value={password} onChange={event=>setPassword(event.target.value)}/></label>
        <button type="submit" disabled={busy}>{busy?'Signing in…':'Open dashboard'} <ArrowUpRight aria-hidden size={16}/></button>
        {error&&<p role="alert" className="v-admin-inline-error">{error}</p>}</form>
      </section>:
      <div className="v-admin-body">
        <HarnessPreview/>
        <div className="v-admin-usage">
          <section className="v-admin-panel" aria-labelledby="measured-title">
            <div className="v-admin-usage-header"><div><p className="v-admin-kicker">RECORDED ACTIVITY</p><h2 id="measured-title">Measured usage</h2></div>
              <button type="button" aria-label="Refresh measured usage" disabled={busy} onClick={()=>{void perform(async()=>{setUsage(await request<Usage>(paths.usage));setNote('Measured usage refreshed.');});}}><ArrowClockwise aria-hidden/></button></div>
            <dl className="v-admin-totals"><div><dt>Physics compute hours</dt><dd>{format.format(usage.physics_compute_hours)}</dd></div>
              <div><dt>Simulation runs</dt><dd>{format.format(usage.measured_runs)}</dd></div></dl>
            <p>{usage.coverage_since_unix_s?('Records since '+new Date(usage.coverage_since_unix_s*1000).toLocaleDateString()+'. '):'No qualifying records retained yet. '}{usage.coverage_scope}</p>
            <h3>Customers &amp; pay-as-you-go teams</h3><p>Verified team attribution is unavailable.</p>
          </section>
          <section className="v-admin-panel" aria-labelledby="forecast-title">
            <p className="v-admin-kicker">PROJECTION</p><h2 id="forecast-title">Usage forecast</h2>
            <dl className="v-admin-totals"><div><dt>Projected hours</dt><dd>{format.format(usage.forecast.projected_hours)}</dd></div>
              <div><dt>Projected runs</dt><dd>{format.format(usage.forecast.runs)}</dd></div></dl>
            <form onSubmit={event=>{event.preventDefault();edit('save');}} className="v-admin-form">
              <label>Starting hours<input type="number" required min={0} max={1e12} step="any" value={values.hours} onChange={event=>setValues({...values,hours:event.target.value})}/></label>
              <label>Forecast runs<input type="number" required min={0} max={1e12} step={1} value={values.runs} onChange={event=>setValues({...values,runs:event.target.value})}/></label>
              <label>Growth (%)<input type="number" required min={0} max={100} step="any" value={values.rate_percent} onChange={event=>setValues({...values,rate_percent:event.target.value})}/></label>
              <label>Frequency<select value={values.interval_minutes} onChange={event=>setValues({...values,interval_minutes:event.target.value})}><option value="1">Every minute</option><option value="60">Every hour</option></select></label>
              <div className="v-admin-actions">
                <button type="submit" disabled={busy}>Save forecast</button>
                {usage.forecast.running_since!=null?<button type="button" disabled={busy} onClick={()=>edit('pause')}>Pause growth</button>:
                  <button type="button" disabled={busy} onClick={event=>{if(event.currentTarget.form?.reportValidity())edit('start');}}>Start growth</button>}
                <button type="button" disabled={busy} onClick={()=>edit('reset')}>Reset to measured baseline</button>
              </div>
            </form>
          </section>
        </div>
        {error&&<p role="alert" className="v-admin-inline-error">{error}</p>}
        <p role="status">{note}</p>
      </div>}
  </main>;
}
