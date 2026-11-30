import { useEffect, useState } from 'react';
import { api } from './api';
import type { Branch } from './domain';
import type { components } from './generated/api';

type Status=components['schemas']['FirmwareStatus'];
type Target=Status['target'];

export default function BranchDownloads({branch,robotic}:{branch:Branch;robotic:boolean}){
  const [target,setTarget]=useState<Target>('esp32');
  const [build,setBuild]=useState<Status|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const pending=build?.status==='queued'||build?.status==='building'||build?.status==='verifying';
  const id=build?.id;
  const download=()=>run(()=>api.download(branch.experiment_id,branch.id));
  function run(operation:()=>Promise<void>){
    setBusy(true);setError('');
    void operation().catch((reason:unknown)=>setError(reason instanceof Error?reason.message:'Export failed.')).finally(()=>setBusy(false));
  }
  useEffect(()=>{
    if(!pending||!id)return;
    let active=true;
    let timer:number;
    const poll=async()=>{
      try{
        const result=await api.firmwareStatus(branch.experiment_id,branch.id,id);
        if(!active)return;
        setBuild(result);setError('');
        if(result.status==='queued'||result.status==='building'||result.status==='verifying'){
          timer=window.setTimeout(poll,1800);
        }
      }catch(reason){
        if(!active)return;
        if([401,403,404].includes((reason as {status?:number})?.status??0)){
          setBuild(null);setError('This build is unavailable. Reopen its owning workspace and try again.');return;
        }
        setError('Build status could not be reached. Retryingâ€¦');
        timer=window.setTimeout(poll,4000);
      }
    };
    timer=window.setTimeout(poll,1200);
    return()=>{active=false;window.clearTimeout(timer);};
  },[branch.experiment_id,branch.id,id,pending]);
  const status=build?.status;
  const descriptions={queued:'Queued for the firmware worker.',building:'ESP-IDF is compiling the image.',verifying:'Verifying the board image and flash layout.',
    ready:'Commissioning image verified. Motor outputs are disabled.',failed:build?.error??'The build failed.'};
  return <section className="branch-downloads" aria-label="Experiment exports">
    <button type="button" className="secondary" disabled={busy} onClick={download}>Export JSON</button>
    {robotic&&branch.evaluation.success&&!!branch.trace.length&&<details>
      <summary>Build firmware (.bin)</summary>
      <p>Compile a commissioning image. Motor outputs stay disabled until a physical arm passes qualification.</p>
      <label>Board profile<select value={target} disabled={busy||pending} onChange={event=>{setTarget(event.target.value as Target);setBuild(null);setError('');}}>
        <option value="esp32">Classic ESP32 Â· 4 MB DIO</option><option value="esp32s3">ESP32-S3 Â· 4 MB DIO</option></select></label>
      <button type="button" className="secondary" disabled={busy||pending} onClick={()=>run(async()=>setBuild(await api.buildFirmware(branch.experiment_id,branch.id,target)))}>{status==='failed'?'Retry build':'Build commissioning image'}</button>
      {status&&<p role="status">{descriptions[status]}</p>}
      {build?.manifest&&<div>
        <button type="button" className="secondary" disabled={busy} onClick={()=>run(()=>api.downloadFirmware(branch.experiment_id,branch.id,build.id,build.target))}>Download .bin</button>
        <details><summary>Flash layout and checksum</summary><dl>
          <dt>Target profile</dt><dd>{build.manifest.profile}</dd>
          <dt>Write offset</dt><dd>0x{build.manifest.flash_offset.toString(16)}</dd>
          <dt>SHA-256</dt><dd className="branch-hash">{build.manifest.sha256}</dd>
          <dt>Source evidence SHA-256</dt><dd className="branch-hash">{build.manifest.source_sha256}</dd>
        </dl></details>
      </div>}
    </details>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
