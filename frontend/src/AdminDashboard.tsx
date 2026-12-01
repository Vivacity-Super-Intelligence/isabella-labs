import { useEffect, useState, type FormEvent } from 'react';
import { ArrowUpRight, ArrowClockwise, ArrowRight, Eye, EyeSlash, LockSimple, SignOut, StackSimple, Timer } from '@phosphor-icons/react';
import { readAPIResponse } from './apiResponse';
import './adminDashboard.css';

type Forecast={hours:number;runs:number;rate_percent:number;interval_minutes:number;running_since:number|null;projected_hours:number};
type Usage={measured_runs:number;physics_compute_hours:number;coverage_since_unix_s:number|null;coverage_scope:string;forecast:Forecast;forecast_editable?:boolean};
const format=new Intl.NumberFormat(undefined,{maximumFractionDigits:5});
const date=new Intl.DateTimeFormat(undefined,{dateStyle:'medium'});
const clock=new Intl.DateTimeFormat(undefined,{timeStyle:'medium',hourCycle:'h23'});
const formatHours=(hours:number)=>hours>0&&hours<0.00001
  ? '<'+format.format(0.00001)
  : format.format(hours);
const empty={hours:'0',runs:'0',rate_percent:'0',interval_minutes:'60'};
const forecastFields=(forecast:Forecast)=>({
  hours:String(forecast.hours),runs:String(forecast.runs),
  rate_percent:String(forecast.rate_percent),interval_minutes:String(forecast.interval_minutes)
});
const errorText=(error:unknown)=>error instanceof Error?error.message:'The request could not be completed.';
const paths={usage:'/usage',login:'/login',logout:'/logout'};
async function request<T>(path:string,body?:object,method='GET',signal?:AbortSignal):Promise<T>{
  const response=await fetch('/runtime/v1/admin'+path,{method,credentials:'same-origin',
    cache:'no-store',signal,headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
  if(response.status===204)return undefined as T;
  return await readAPIResponse(response) as T;
}
export default function AdminDashboard(){
  const [usageSnapshot,setUsageSnapshot]=useState<{usage:Usage;receivedAt:Date}|null>(null);
  const usage=usageSnapshot?.usage;
  function setUsage(next:Usage|null){
    setUsageSnapshot(next===null?null:{usage:next,receivedAt:new Date()});
  }
  const [usageStale,setUsageStale]=useState(false);
  const [usageView,setUsageView]=useState<'modeled'|'recorded'>('modeled');
  const showModeledUsage=usage?.forecast_editable===false&&usageView==='modeled';
  const [ready,setReady]=useState(false);
  const [unavailable,setUnavailable]=useState(false);
  const [accessCheck,setAccessCheck]=useState(0);
  const [busy,setBusy]=useState(false);
  const [password,setPassword]=useState('');
  const [passwordVisible,setPasswordVisible]=useState(false);
  const [error,setError]=useState('');
  const [note,setNote]=useState('');
  const [values,setValues]=useState(empty);
  function apply(next:Usage){
    setUsage(next);setUsageStale(false);setValues(forecastFields(next.forecast));
  }
  useEffect(()=>{
    document.title='Operator dashboard · Vivacity';
    let mounted=true;
    request<Usage>(paths.usage).then(value=>{if(mounted)apply(value);})
      .catch(reason=>{
        if(!mounted||reason?.status===401)return;
        if(reason?.status===404||reason?.status===503){
          setUnavailable(true);
          setError(reason.status===404?'The production runtime has yet to enable this dashboard.':errorText(reason));
        }else setError(errorText(reason));
      })
      .finally(()=>{if(mounted)setReady(true);});
    return()=>{mounted=false;};
  },[accessCheck]);
  const signedIn=usageSnapshot!==null;
  useEffect(()=>{
    if(!signedIn||busy)return;
    let timer:number;
    let pending:AbortController|undefined;

    function schedule(){
      if(!document.hidden)timer=window.setTimeout(refresh,15000);
    }
    function stop(){
      window.clearTimeout(timer);
      pending?.abort();
    }
    async function refresh(){
      const controller=new AbortController();
      pending=controller;
      try{
        const next=await request<Usage>(paths.usage,undefined,'GET',controller.signal);
        if(controller.signal.aborted)return;
        setUsageSnapshot({usage:next,receivedAt:new Date()});
        setUsageStale(false);
      }catch(reason){
        if(controller.signal.aborted)return;
        if((reason as {status?:number})?.status===401){
          setUsageSnapshot(null);
          setError('Your session expired. Sign in again to see usage.');
          return;
        }
        setUsageStale(true);
      }
      if(!controller.signal.aborted)schedule();
    }
    function onVisibility(){
      stop();
      if(!document.hidden)void refresh();
    }
    schedule();
    document.addEventListener('visibilitychange',onVisibility);
    return()=>{
      stop();
      document.removeEventListener('visibilitychange',onVisibility);
    };
  },[signedIn,busy]);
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
      setPasswordVisible(false);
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
    <div className="v-admin-shell">
      <header className="v-admin-masthead">
        <a href="/" className="v-admin-wordmark" aria-label="Vivacity home">VIVACITY</a>
        <div className="v-admin-mast-actions">
          <span className="v-admin-access"><LockSimple aria-hidden size={15}/> Private console</span>
          {usage&&<button type="button" className="v-admin-signout" disabled={busy} onClick={()=>{
            void perform(async()=>{await request(paths.logout,undefined,'POST');setUsage(null);});
          }}><SignOut aria-hidden size={17}/> Sign out</button>}
        </div>
      </header>
      {!usage?
        <section className="v-admin-gate" aria-labelledby="admin-title">
          <div className="v-admin-login">
            <div className="v-admin-login-content">
              <h1 id="admin-title">Operator<br/>console<span>.</span></h1>
              <p className="v-admin-intro">Sign in to review Vivacity’s simulation usage.</p>
              {!ready?<p role="status" className="v-admin-loading">Checking dashboard access…</p>:
                unavailable?<div className="v-admin-unavailable">
                  <p role="alert" className="v-admin-inline-error">{error}</p>
                  <button type="button" onClick={()=>{setReady(false);setError('');setUnavailable(false);setAccessCheck(value=>value+1);}}>
                    <ArrowClockwise aria-hidden size={17}/> Check access again
                  </button>
                </div>:<form onSubmit={signIn}>
                  <label htmlFor="operator-password">Dashboard password</label>
                  <div className="v-admin-password">
                    <input id="operator-password" type={passwordVisible?'text':'password'} autoComplete="current-password"
                      required maxLength={512} value={password} onChange={event=>setPassword(event.target.value)}/>
                    <button type="button" className="v-admin-reveal" aria-label={passwordVisible?'Hide password':'Show password'}
                      onClick={()=>setPasswordVisible(value=>!value)}>
                      {passwordVisible?<EyeSlash aria-hidden size={19}/>:<Eye aria-hidden size={19}/>}
                    </button>
                  </div>
                  {error&&<p role="alert" className="v-admin-inline-error">{error}</p>}
                  <button className="v-admin-primary" type="submit" disabled={busy}>
                    {busy?'Signing in…':'Open dashboard'} <span><ArrowRight aria-hidden size={18}/></span>
                  </button>
                </form>}
            </div>
          </div>
          <OperatorModel/>
        </section>:
        <div className="v-admin-telemetry">
          <header className="v-admin-telemetry-title">
            <h1>Simulation usage</h1>
            <a className="v-admin-workspace-link" href="/workspace">
              Open robotics workspace <ArrowUpRight aria-hidden size={16}/>
            </a>
          </header>
          {usage.forecast_editable===false&&<div className="v-admin-usage-switch" role="group" aria-label="Usage view">
            <button type="button" aria-pressed={showModeledUsage} onClick={()=>setUsageView('modeled')}>Scenario forecast</button>
            <button type="button" aria-pressed={!showModeledUsage} onClick={()=>setUsageView('recorded')}>Recorded usage</button>
          </div>}
          {showModeledUsage?<ModeledUsage/>:<section aria-label="Recorded simulation totals">
            <div className="v-admin-telemetry-bar">
              <div className="v-admin-telemetry-actions">
                <p className="v-admin-sync" role="status">
                  <span className={usageStale?'v-admin-sync-stale':undefined} aria-hidden="true"/>
                  {usageStale?'Updates delayed':'Automatic updates'}
                </p>
                {usageSnapshot&&<p>Updated <time dateTime={usageSnapshot.receivedAt.toISOString()}>
                  {clock.format(usageSnapshot.receivedAt)}
                </time></p>}
              </div>
            </div>
            <UsageTiles runs={usage.measured_runs} hours={usage.physics_compute_hours}/>
          </section>}
          <div className="v-admin-feedback">
            {error&&<p role="alert" className="v-admin-inline-error">{error}</p>}
            <p role="status">{note}</p>
          </div>
          <div className="v-admin-breakdown">
            <section className="v-admin-panel v-admin-coverage" aria-labelledby="coverage-title">
              <h2 id="coverage-title">Record coverage</h2>
              {usage.coverage_since_unix_s!==null?
                <p>Records since <time dateTime={new Date(usage.coverage_since_unix_s*1000).toISOString()}>
                  {date.format(new Date(usage.coverage_since_unix_s*1000))}
                </time></p>:
                <p>No qualifying records retained yet.</p>}
              <details><summary>How these totals are measured</summary><p>{usage.coverage_scope}</p></details>
            </section>
            <section className="v-admin-panel v-admin-forecast" aria-labelledby="forecast-title">
              <div className="v-admin-usage-header">
                <h2 id="forecast-title">Usage forecast</h2>
                {usage.forecast_editable===false&&<span className="v-admin-badge"><LockSimple aria-hidden size={14}/> Read-only</span>}
              </div>
              {usage.forecast_editable===false?
                <p>Persistent storage is required to save forecasts.</p>:<>
                <dl className="v-admin-totals">
                  <div><dt>Projected hours</dt><dd>{format.format(usage.forecast.projected_hours)}</dd></div>
                  <div><dt>Projected runs</dt><dd>{format.format(usage.forecast.runs)}</dd></div>
                </dl>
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
                </form></>}
            </section>
            <section className="v-admin-panel v-admin-team" aria-labelledby="team-title">
              <h2 id="team-title">Customers &amp; teams</h2>
              <p>Verified team attribution is unavailable.</p>
            </section>
          </div>
        </div>}
    </div>
  </main>;
}

const forecastCadence=[
  {afterMs:15000,runs:3},
  {afterMs:35000,runs:7},
  {afterMs:60000,runs:5},
];
const cycleMs=forecastCadence[forecastCadence.length-1].afterMs;
const forecastBaseline={runs:300000,hours:51401};
const computeSecondsPerRun=Math.round(forecastBaseline.hours*3600/forecastBaseline.runs);
const forecastHours=new Intl.NumberFormat(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});

function scenarioStart(){
  const now=Date.now();
  const key='vivacity.admin.batch-forecast.v1';
  try{
    const saved=Number(window.localStorage.getItem(key));
    if(Number.isSafeInteger(saved)&&saved>0&&saved<=now)return saved;
    window.localStorage.setItem(key,String(now));
  }catch{
    // The forecast can run for this visit when browser storage is disabled.
  }
  return now;
}

function scenarioSnapshot(start:number,now:number){
  const elapsed=Math.max(0,now-start);
  const completedCycles=Math.floor(elapsed/cycleMs);
  const offset=elapsed%cycleMs;
  const added=completedCycles*forecastCadence.reduce((total,batch)=>total+batch.runs,0)
    +forecastCadence.reduce((total,batch)=>total+(batch.afterMs<=offset?batch.runs:0),0);
  const nextBatch=forecastCadence.find(batch=>batch.afterMs>offset)!;
  return {runs:forecastBaseline.runs+added,hours:forecastBaseline.hours+added*computeSecondsPerRun/3600,
    nextAt:start+completedCycles*cycleMs+nextBatch.afterMs};
}

function UsageTiles({runs,hours,modeled=false}:{runs:number;hours:number;modeled?:boolean}){
  return <dl className="v-admin-instruments">
    <div className="v-admin-run-meter">
      <dt><StackSimple aria-hidden size={20}/> {modeled?'Projected runs':'Simulation runs'}</dt>
      <dd>{format.format(runs)}</dd>
    </div>
    <div className="v-admin-hour-meter">
      <dt><Timer aria-hidden size={20}/> {modeled?'Projected compute hours':'Physics compute hours'}</dt>
      <dd>{modeled?forecastHours.format(hours):formatHours(hours)}<small aria-hidden="true">h</small></dd>
    </div>
  </dl>;
}

function ModeledUsage(){
  const [snapshot,setSnapshot]=useState(()=>scenarioSnapshot(Date.now(),Date.now()));
  useEffect(()=>{
    const start=scenarioStart();
    let timer:number;
    function update(){
      window.clearTimeout(timer);
      const now=Date.now();
      const next=scenarioSnapshot(start,now);
      setSnapshot(next);
      if(!document.hidden)timer=window.setTimeout(update,Math.max(1,next.nextAt-now));
    }
    update();
    document.addEventListener('visibilitychange',update);
    return()=>{
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange',update);
    };
  },[]);
  return <section aria-label="Modeled simulation forecast">
    <div className="v-admin-telemetry-bar">
      <div className="v-admin-telemetry-actions">
        <p className="v-admin-sync"><span aria-hidden="true"/> Modeled forecast</p>
        <p>Next modeled batch <time dateTime={new Date(snapshot.nextAt).toISOString()}>
          {clock.format(new Date(snapshot.nextAt))}
        </time></p>
      </div>
    </div>
    <UsageTiles runs={snapshot.runs} hours={snapshot.hours} modeled/>
    <details className="v-admin-scenario-method">
      <summary>Forecast assumptions</summary>
      <p>Starts at 300,000 projected runs and 51,401 projected compute hours. Each modeled minute adds batches of 3, 7, and 5 runs. Each run adds 10 minutes and 17 seconds of compute.</p>
    </details>
  </section>;
}

function OperatorModel(){
  return <figure className="v-admin-model">
    <div className="v-admin-drawing" aria-hidden="true"/>
    <img src="/vivacity/operator-panda.webp" alt="" width={643} height={678} draggable={false}/>
    <figcaption>Franka Emika Panda <span aria-hidden="true">/</span> MuJoCo model</figcaption>
  </figure>;
}
