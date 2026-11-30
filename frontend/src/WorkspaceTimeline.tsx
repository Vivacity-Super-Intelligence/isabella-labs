import {ArrowClockwise, ArrowRight, Pause, Play, SkipBack, SkipForward} from '@phosphor-icons/react';
import type {Branch, RobotFrame} from './domain';

type Playback = {
  frames:RobotFrame[]; position:number; duration:number; speed:number; playing:boolean;
  toggle:()=>void; seek:(seconds:number)=>void; setSpeed:(speed:number)=>void; exit:()=>void;
};

export default function WorkspaceTimeline({time,status,branch,replay,canReplay,loadingReplay,openReplay,disabled,active,pausing,paused,run,pause,stop,reset}: {
  time:number; status:string; branch?:Branch; replay:Playback|null; canReplay:boolean;
  loadingReplay:boolean; openReplay:()=>void; disabled:boolean; active:boolean;
  pausing:boolean; paused:boolean; run:()=>void; pause:()=>void; stop:()=>void; reset:()=>void;
}) {
  const first = replay?.frames[0].time ?? 0;
  const absolute = first + (replay?.position ?? 0);
  const previous = replay?.frames.filter(frame=>frame.time < absolute - 1e-8).at(-1);
  const next = replay?.frames.find(frame=>frame.time > absolute + 1e-8);
  const phaseMarkers = replay?.frames.flatMap((frame,index,frames)=>{
    return index>0&&frame.phase&&frame.phase!==frames[index-1].phase ? [{time:frame.time,phase:frame.phase}] : [];
  }) ?? [];
  return <section className="workspace-timeline" aria-label="Simulation and replay controls">
    <div className="workspace-time-bar">
      <div className="workspace-playback-buttons">
        {replay?<><button type="button" aria-label="Previous recorded frame" disabled={!previous} onClick={()=>previous&&replay.seek(previous.time-first)}><SkipBack size={16}/></button>
          <button type="button" aria-label={replay.playing?'Pause replay':'Resume replay'} onClick={replay.toggle}>{replay.playing?<Pause size={17}/>:<Play size={17}/>}</button>
          <button type="button" aria-label="Next recorded frame" disabled={!next} onClick={()=>next&&replay.seek(next.time-first)}><SkipForward size={16}/></button></>:
          <button type="button" disabled={!canReplay||loadingReplay} onClick={openReplay}><Play size={15}/>{loadingReplay?'Loading replay…':'Replay trajectory'}</button>}
      </div>
      <div className="workspace-scrub">
        <input type="range" aria-label="Replay time" min={0} max={replay?.duration||1} step="any"
          value={replay?.position??0} disabled={!replay} onChange={event=>replay?.seek(Number(event.target.value))}/>
        {replay&&replay.duration>0&&<div className="workspace-timeline-markers" aria-hidden="true">
          {phaseMarkers.map(item=><i key={`${item.time}-${item.phase}`} title={item.phase.replaceAll('_',' ')} style={{left:`${(item.time-first)/replay.duration*100}%`}}/>)}
          {branch&&<i className={branch.evaluation.success?'pass':'fail'} title={branch.evaluation.success?'PASS':'FAIL'} style={{left:'100%'}}/>}
        </div>}
      </div>
      <select aria-label="Replay speed" value={replay?.speed??1} disabled={!replay} onChange={event=>replay?.setSpeed(Number(event.target.value))}>
        {[.5,1,2,4].map(speed=><option key={speed} value={speed}>{speed}×</option>)}
      </select>
      {replay&&<button type="button" onClick={replay.exit}>Exit replay</button>}
    </div>
    <div className="workspace-run-bar">
      <div className="workspace-clock"><strong className="workspace-mono">{time.toFixed(3)} s</strong><span>{status}</span></div>
      <div className="workspace-run-actions">
        {active?<><button type="button" disabled={pausing} onClick={pause}>{paused?'Resume simulation':'Pause simulation'}</button><button type="button" disabled={pausing} onClick={stop}>Stop experiments</button></>:
          <button type="button" className="workspace-run-primary" disabled={disabled} onClick={run}>Start experiments <ArrowRight size={17}/></button>}
        <button type="button" disabled={disabled||active} onClick={reset}><ArrowClockwise size={16}/>Reset world</button>
      </div>
    </div>
  </section>;
}
