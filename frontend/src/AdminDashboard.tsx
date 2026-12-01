import { useEffect, useState, type FormEvent } from 'react';
import { ArrowUpRight, ArrowClockwise } from '@phosphor-icons/react';
import { readAPIResponse } from './apiResponse';
import './adminDashboard.css';

type Forecast={hours:number;runs:number;rate_percent:number;interval_minutes:number;running_since:number|null;projected_hours:number};
type Usage={measured_runs:number;physics_compute_hours:number;coverage_since_unix_s:number|null;coverage_scope:string;forecast:Forecast;forecast_editable?:boolean};
const format=new Intl.NumberFormat(undefined,{maximumFractionDigits:5});
const empty={hours:'0',runs:'0',rate_percent:'0',interval_minutes:'60'};
const forecastFields=(forecast:Forecast)=>({
  hours:String(forecast.hours),runs:String(forecast.runs),
  rate_percent:String(forecast.rate_percent),interval_minutes:String(forecast.interval_minutes)
});
const errorText=(error:unknown)=>error instanceof Error?error.message:'The request could not be completed.';
const paths={usage:'/usage',login:'/login',logout:'/logout'};
async function request<T>(path:string,body?:object,method='GET'):Promise<T>{
  const response=await fetch('/runtime/v1/admin'+path,{method,credentials:'same-origin',
    cache:'no-store',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
  if(response.status===204)return undefined as T;
  return await readAPIResponse(response) as T;
}
export default function AdminDashboard(){
  const [usage,setUsage]=useState<Usage|null>(null);
  const [ready,setReady]=useState(false);
  const [unavailable,setUnavailable]=useState(false);
  const [accessCheck,setAccessCheck]=useState(0);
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
        {unavailable?<div className="v-admin-unavailable">
          <p role="alert" className="v-admin-inline-error">{error}</p>
          <button type="button" onClick={()=>{setReady(false);setError('');setUnavailable(false);setAccessCheck(value=>value+1);}}>Check access again</button>
        </div>:<form onSubmit={signIn}><label>Dashboard password<input type="password" autoComplete="current-password" required maxLength={512}
          value={password} onChange={event=>setPassword(event.target.value)}/></label>
        <button type="submit" disabled={busy}>{busy?'Signing in…':'Open dashboard'} <ArrowUpRight aria-hidden size={16}/></button>
        {error&&<p role="alert" className="v-admin-inline-error">{error}</p>}</form>}
      </section>:
      <div className="v-admin-body">
        <h1>Simulation usage</h1>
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
            {usage.forecast_editable===false?<p>Saving a forecast requires persistent storage. Measured usage is available from the current runtime.</p>:<>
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
            </form></>}
          </section>
        </div>
        {error&&<p role="alert" className="v-admin-inline-error">{error}</p>}
        <p role="status">{note}</p>
      </div>}
  </main>;
}
