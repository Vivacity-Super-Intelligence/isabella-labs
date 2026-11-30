import {API} from './api';
import {fetchRuntime} from './apiTransport';
import {factoryApi} from './factoryApi';
import {workspaceApi,workspaceToken,type Run} from './workspaceApi';
import type {components} from './generated/api';

const sessionPrefix='vivacity:cli:session:';
const importPrefix='vivacity:cli:import:';
const identifier=/^[a-zA-Z0-9_-]{1,128}$/;
const capability=/^[a-zA-Z0-9_-]{32,128}$/;
type Kind='workspace'|'factory'|'humanoid'|'import';
type Session=components['schemas']['SessionResponse'];
type Experiment=components['schemas']['ExperimentResponse'];
type ImportRecord=components['schemas']['ImportResponse'];
type HumanoidSummary={
  id:string;status:string;created_unix_s:number;steps_completed:number;sim_time_s:number;error:string|null;
  request:{action:string;robot_id:string};
  result:{task_success:boolean;failure_reason:string|null}|null;
};
type HistoryRow={
  id:string;kind:Kind;backend:string;task:string;status:string;
  created_unix_s?:number;success?:boolean;detail?:string;
  measurements:Record<string,number>;
};

function remember(key:string,value:string){
  try{localStorage.setItem(key,value);}catch{/* Browser history is a best-effort cache. */}
}

export function rememberSimulationSession(id:string,token:string){
  if(identifier.test(id)&&capability.test(token))remember(sessionPrefix+id,token);
}

export function rememberSimulationImport(id:string){
  if(identifier.test(id))remember(importPrefix+id,'1');
}

function localReferences(){
  const sessions=new Map<string,string>();
  const imports=new Set<string>();
  for(let index=0;index<localStorage.length;index++){
    const key=localStorage.key(index);
    if(!key)continue;
    if(key.startsWith(sessionPrefix)){
      const token=localStorage.getItem(key);
      const id=key.slice(sessionPrefix.length);
      if(token&&capability.test(token)&&identifier.test(id))sessions.set(id,token);
    }else if(key.startsWith('vivacity:robotics-v2:')&&key.endsWith(':session')){
      const id=localStorage.getItem(key);
      const token=localStorage.getItem(key.slice(0,-'session'.length)+'token');
      if(id&&token&&identifier.test(id)&&capability.test(token))sessions.set(id,token);
    }else if(key.startsWith(importPrefix)){
      const id=key.slice(importPrefix.length);
      if(identifier.test(id))imports.add(id);
    }
  }
  const lastImport=localStorage.getItem('vivacity:import');
  if(lastImport&&identifier.test(lastImport))imports.add(lastImport);
  return {sessions,imports};
}

const measurementKeys=['simulation_steps','physics_wall_seconds','job_wall_seconds','sim_time_s','goal_error_m','validation_count','successful_validations'] as const;
function measures(values:Record<string,unknown>){
  return Object.fromEntries(measurementKeys.flatMap(key=>{
    const value=values[key];
    return typeof value==='number'&&Number.isFinite(value)?[[key,value]]:[];
  }));
}

function workspaceRow(experiment:Experiment,session:Session,entry?:Run['experiments'][number],task?:string):HistoryRow{
  const result=experiment.result as {execution_evaluation?:{success?:boolean;status?:string;goal_error_m?:number}};
  const evaluation=result.execution_evaluation??entry?.evaluations.find(branch=>branch.branch_id===experiment.selected_branch_id)?.evaluation;
  return {id:experiment.id,kind:'workspace',backend:session.backend,task:task??'',
    status:experiment.status,created_unix_s:session.started_unix_s,
    success:typeof evaluation?.success==='boolean'?evaluation.success:undefined,
    detail:experiment.error??(typeof evaluation?.status==='string'?evaluation.status:undefined),
    measurements:measures({...experiment.performance,goal_error_m:evaluation?.goal_error_m,
      validation_count:entry?.validation_count,successful_validations:entry?.successful_validations})};
}

async function read<T>(path:string,headers:Record<string,string>):Promise<T>{
  const response=await fetchRuntime(API+path,{headers,signal:AbortSignal.timeout(25000)});
  if(!response.ok)throw new Error('HTTP '+response.status);
  return await response.json() as T;
}

export async function downloadCliHistory(current?:Experiment|null){
  const {sessions,imports}=localReferences();
  const rows=new Map<string,HistoryRow>();
  const unavailable:string[]=[];
  const add=(row:HistoryRow)=>{
    if(identifier.test(row.id))rows.set(row.kind+':'+row.id,row);
  };
  const attempt=async(label:string,action:()=>Promise<void>)=>{
    try{await action();}catch{unavailable.push(label+' could not be retrieved.');}
  };

  await attempt('Saved workspace runs',async()=>{
    for(const run of await workspaceApi.runs()){
      const operation=run.initial_configuration.config.physical_operation??run.initial_configuration.config.task;
      for(const entry of run.experiments)add(workspaceRow(entry.experiment,run.session,entry,typeof operation==='string'?operation:undefined));
      sessions.delete(run.session_id);
    }
  });

  const jobs=[...sessions].map(([id,token])=>()=>attempt('Workspace session '+id,async()=>{
    const headers={'X-Session-Token':token};
    const session=await read<Session>('/v1/sessions/'+encodeURIComponent(id),headers);
    const experimentIds=new Set([...session.experiments,...(session.experiment_id?[session.experiment_id]:[])]);
    for(const eid of experimentIds){
      if(!identifier.test(eid))continue;
      await attempt('Workspace experiment '+eid,async()=>{
        const experiment=current?.id===eid?current:await read<Experiment>('/v1/experiments/'+encodeURIComponent(eid),headers);
        add(workspaceRow(experiment,session));
      });
    }
  }));
  jobs.push(()=>attempt('Factory runs',async()=>{
    for(const run of await factoryApi.history())add({
      id:run.id,kind:'factory',backend:'mujoco',task:run.mode??'production',
      status:run.status,created_unix_s:run.created_at,detail:run.error??undefined,
      measurements:measures(run.metrics)
    });
  }));
  const headers={'X-Workspace-Token':workspaceToken()};
  for(const robot of ['unitree_g1','apptronik_apollo','unitree_h1'])jobs.push(()=>attempt('Humanoid '+robot,async()=>{
    const trials=await read<HumanoidSummary[]>('/v1/robotics/humanoids/experiments?robot_id='+robot,headers);
    for(const trial of trials)add({id:trial.id,kind:'humanoid',backend:'mujoco',task:trial.request.action,
      status:trial.status,created_unix_s:trial.created_unix_s,success:trial.result?.task_success,
      detail:trial.error??trial.result?.failure_reason??undefined,
      measurements:measures({simulation_steps:trial.steps_completed,sim_time_s:trial.sim_time_s})});
  }));
  for(const id of imports)jobs.push(()=>attempt('Imported robot '+id,async()=>{
    const item=await read<ImportRecord>('/v1/imports/'+encodeURIComponent(id),headers);
    const trial=item.task_trial;
    if(trial)add({id:trial.id,kind:'import',backend:'mujoco',task:trial.task,status:trial.status,
      measurements:measures({...trial.measurements,simulation_steps:trial.completed_steps})});
  }));
  for(let index=0;index<jobs.length;index+=3)await Promise.all(jobs.slice(index,index+3).map(job=>job()));

  const archive={schema_version:'vivacity.cli-history/1.0',runtime:API,records:[...rows.values()],unavailable};
  const source=URL.createObjectURL(new Blob([JSON.stringify(archive,null,2)],{type:'application/json'}));
  const link=document.createElement('a');
  link.href=source;link.download='vivacity-cli-history.json';link.click();
  setTimeout(()=>URL.revokeObjectURL(source),1000);
  return {count:rows.size,unavailable:unavailable.length};
}
