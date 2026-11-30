import {useEffect,useRef,useState} from 'react';
import {API,api,errorMessage,type EditorEntity,type EditorProperty,type WorldEditor,type WorldVersion} from './api';
import type {World} from './domain';
import {workspaceApi,type Configuration} from './workspaceApi';
import {pythonExample,workspaceSessionOptions} from './workspacePython';

type Action='add'|'duplicate'|'delete';
type Props={world:World;selected:string;select:(id:string)=>void;disabled:boolean;
  editProperty:(entity:string,key:string,value:number|boolean|string)=>Promise<boolean>;
  editGeometry:(action:Action,entity?:string,kind?:'box'|'cylinder')=>Promise<boolean>;
  restoreVersion:(revision:number)=>Promise<boolean>;
  apply:(config:Record<string,unknown>)=>Promise<boolean|void>;configuration?:Configuration};

function PropertyField({entity,property,disabled,commit}:{entity:EditorEntity;property:EditorProperty;disabled:boolean;commit:(entity:string,key:string,value:number|boolean|string)=>Promise<boolean>}){
  const display=(value:EditorProperty['value'])=>property.data_type==='boolean'?Boolean(value):
    typeof value==='number'?String(Number(value.toPrecision(6))):String(value??'');
  const [draft,setDraft]=useState<string|boolean>(()=>display(property.value));
  const [saving,setSaving]=useState(false),[error,setError]=useState('');
  useEffect(()=>{setDraft(display(property.value));setError('');},[property.value]);
  const changed=property.data_type==='boolean'?draft!==property.value:property.data_type==='number'?
    property.value===null?String(draft).trim()!=='':Math.abs(Number(draft)-Number(property.value))>1e-6:
    String(draft)!==String(property.value??'');
  const number=Number(draft);
  const invalid=property.data_type==='number'&&(String(draft).trim()===''||!Number.isFinite(number)||
    (property.minimum!==null&&number<property.minimum)||(property.maximum!==null&&number>property.maximum));
  const save=async()=>{
    if(invalid||!changed||disabled)return;
    setSaving(true);setError('');
    const value=property.data_type==='number'?Number(draft):draft;
    const okay=await commit(entity.id,property.key,value);
    if(!okay)setError('The physical change was rejected. Check the range or reload the latest world version.');
    setSaving(false);
  };
  const id=`physical-${entity.id.replaceAll(':','-')}-${property.key}`;
  return <div className="physical-property">
    <label htmlFor={id}>{property.label}{property.unit&&<span>{property.unit}</span>}</label>
    <div className="physical-property-input">
      {property.data_type==='boolean'?<input id={id} type="checkbox" checked={Boolean(draft)} disabled={disabled||!property.editable} onChange={event=>setDraft(event.target.checked)}/>:
        property.data_type==='choice'?<select id={id} value={String(draft)} disabled={disabled||!property.editable} onChange={event=>setDraft(event.target.value)}>{property.choices.map(choice=><option key={choice} value={choice}>{choice.replaceAll('_',' ')}</option>)}</select>:
          <input id={id} className="workspace-mono" type="number" inputMode="decimal" min={property.minimum??undefined} max={property.maximum??undefined} step="any" value={draft as string} placeholder={property.value===null?'Not set':undefined} disabled={disabled||!property.editable} onChange={event=>setDraft(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'){event.preventDefault();void save();}}}/>}
      {property.editable&&<button type="button" disabled={disabled||saving||!changed||invalid} onClick={()=>void save()}>{saving?'Applying…':'Apply'}</button>}
    </div>
    {property.key==='gripper_force'&&<input className="workspace-force-slider" type="range" aria-label="Gripper force scale slider"
      min={property.minimum??.05} max={property.maximum??1} step={property.step??.01}
      value={Number.isFinite(number)&&String(draft).trim()!==''?number:Number(property.value)}
      disabled={disabled||saving||!property.editable} onChange={event=>setDraft(event.target.value)}/>}

    {changed&&property.editable&&<small>Applying resets the simulation and creates a new world version.</small>}
    {error&&<p role="alert" className="negative">{error}</p>}
  </div>;
}

export default function PhysicalWorldEditor({world,selected,select,disabled,editProperty,restoreVersion,configuration}:Props){
  const [editor,setEditor]=useState<WorldEditor|null>(null),[versions,setVersions]=useState<WorldVersion[]>([]);
  const [loading,setLoading]=useState(true),[error,setError]=useState('');
  const [undo,setUndo]=useState<number[]>([]),[redo,setRedo]=useState<number[]>([]);
  const previousRevision=useRef(world.revision),skipRevision=useRef(false);
  const [busy,setBusy]=useState(false),[exporting,setExporting]=useState(false);
  useEffect(()=>{
    const prior=previousRevision.current;
    if(prior===world.revision)return;
    previousRevision.current=world.revision;
    if(skipRevision.current){skipRevision.current=false;return;}
    setUndo(stack=>[...stack,prior]);setRedo([]);
  },[world.revision]);
  useEffect(()=>{
    let active=true;setLoading(true);setError('');
    Promise.all([api.editor(world.id),api.worldVersions(world.id)]).then(([schema,history])=>{
      if(!active)return;setEditor(schema);setVersions(history);setLoading(false);
      if(!schema.entities.some(entity=>entity.id===selected && !entity.id.startsWith('geometry:')))select(schema.entities.find(entity=>entity.id==='object')?.id??schema.entities.find(entity=>!entity.id.startsWith('geometry:'))?.id??'object');
    }).catch(cause=>{if(active){setError(errorMessage(cause));setLoading(false);}});
    return()=>{active=false;};
  },[world.id,world.revision]);
  const visibleEntities=editor?.entities.filter(item=>!item.id.startsWith('geometry:') && (item.id!=='obstacle'||world.config.obstacle_enabled===true))??[];
  const entity=visibleEntities.find(item=>item.id===selected)??visibleEntities[0];
  const record=()=>{setUndo(stack=>[...stack,world.revision]);setRedo([]);};
  const change=async(entityId:string,key:string,value:number|boolean|string)=>{
    skipRevision.current=true;
    const okay=await editProperty(entityId,key,value);
    if(okay)record();else skipRevision.current=false;
    return okay;
  };
  const restore=async(target:number,direction:'undo'|'redo'|'history')=>{
    setBusy(true);setError('');skipRevision.current=true;const okay=await restoreVersion(target);
    if(okay){
      if(direction==='undo'){setUndo(stack=>stack.slice(0,-1));setRedo(stack=>[...stack,world.revision]);}
      else if(direction==='redo'){setRedo(stack=>stack.slice(0,-1));setUndo(stack=>[...stack,world.revision]);}
      else record();
    }else {skipRevision.current=false;setError('The saved version could not be restored. Reload the world and try again.');}
    setBusy(false);
  };
  const download=(body:string,file:string,type:string)=>{
    const url=URL.createObjectURL(new Blob([body],{type}));
    const link=document.createElement('a');link.href=url;link.download=file;link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  const exportWorld=()=>{
    const definition={schema_version:'vivacity.world_definition/1.0',id:world.id,revision:world.revision,
      backend:world.backend,simulator_version:world.simulator_version,seed:world.seed,config:world.config,
      initial_state:world.initial_state};
    download(JSON.stringify(definition,null,2),`vivacity-world-${world.id}-v${world.revision}.json`,'application/json');
  };
  const exportPython=async()=>{
    setExporting(true);setError('');
    try {
      const options=configuration?(await workspaceApi.resolve(configuration)).session:workspaceSessionOptions(world.backend,world.config);
      download(pythonExample(new URL(API,window.location.origin).href,world.backend,world.seed,world.config,options),
        `vivacity-world-v${world.revision}.py`,'text/x-python;charset=utf-8');
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setExporting(false); }
  };
  return <section className="physical-world-editor" aria-labelledby="physical-editor-heading">
    <div className="workspace-editor-heading"><h2 id="physical-editor-heading">Physical World Editor</h2><span className="workspace-version">World v{world.revision}</span></div>
    <div className="physical-actions">
      <button type="button" disabled={disabled||busy||!undo.length} onClick={()=>void restore(undo.at(-1)!,'undo')}>Undo</button>
      <button type="button" disabled={disabled||busy||!redo.length} onClick={()=>void restore(redo.at(-1)!,'redo')}>Redo</button>
      <button type="button" onClick={exportWorld}>Export world</button>
      <button type="button" disabled={exporting} title="Python API example" onClick={()=>void exportPython()}>{exporting?'Exporting…':'Export Python'}</button>
    </div>
    {loading&&<p role="status">Loading supported physical properties…</p>}
    {error&&<p className="negative" role="alert">{error}</p>}
    {editor&&<>
      <label className="physical-select">Inspect
        <select value={entity?.id??''} onChange={event=>select(event.target.value)}>
          {visibleEntities.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      {entity&&<details open className="workspace-property-disclosure" key={world.revision+'-'+entity.id}><summary>{entity.name}</summary><div className="physical-fields">
        {entity.properties.filter(property=>entity.id!=='object'||['mass','friction','half_size_x','half_size_y','half_size_z'].includes(property.key)).map(property=><PropertyField key={property.key} entity={entity} property={property} disabled={disabled||busy} commit={change}/>)}
      </div></details>}
      <div className="workspace-object-quick" aria-label="Quick inspector selection">
        <button type="button" aria-pressed={entity?.id==='object'} onClick={()=>select('object')}>Mass &amp; friction</button>
        {visibleEntities.some(item=>item.id==='robot')&&<button type="button" aria-pressed={entity?.id==='robot'} onClick={()=>select('robot')}>Gripper force</button>}
      </div>
      {entity?.id==='object'&&<p className="small">Heavy objects can exceed the gripper’s capacity; failed grasps are reported by the simulator.</p>}
      <details className="physical-history"><summary>Saved physical versions ({versions.length})</summary><ol>{versions.slice(0,16).map(version=><li key={version.revision}><span>v{version.revision} · {version.reason.replaceAll('_',' ')}</span><button type="button" disabled={disabled||busy||version.revision===world.revision} onClick={()=>void restore(version.revision,'history')}>Restore</button></li>)}</ol></details>

    </>}
  </section>;
}
