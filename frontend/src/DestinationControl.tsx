import {useEffect, useState} from 'react';
import type {Vec3} from './domain';
import {clampDestination, pickupSeparationValid} from './pickupWorkspace';

const directions = [
  {key:'ArrowLeft', label:'Left', glyph:'←', dx:-.02, dy:0},
  {key:'ArrowRight', label:'Right', glyph:'→', dx:.02, dy:0},
  {key:'ArrowUp', label:'Up', glyph:'↑', dx:0, dy:.02},
  {key:'ArrowDown', label:'Down', glyph:'↓', dx:0, dy:-.02},
];

export default function DestinationControl({position, pickup, halfSizes, disabled, move, preview}: {
  position:Vec3; pickup?:Vec3; halfSizes:Vec3; disabled:boolean;
  move:(position:Vec3)=>Promise<boolean>; preview:(position:Vec3|null)=>void;
}) {
  const [draft, setDraft] = useState<Vec3|null>(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [x,y,z] = position;
  useEffect(() => { setDraft(null); }, [x,y,z]);
  useEffect(() => {
    if (disabled && !saving) setDraft(null);
  }, [disabled,saving]);
  useEffect(() => {
    preview(draft);
    return () => preview(null);
  }, [draft,preview]);
  const blocked = disabled || saving;
  const shown = draft ?? position;
  const valid = !pickup || pickupSeparationValid(pickup, shown);
  function nudge(direction: typeof directions[number]) {
    if (blocked) return;
    setFeedback('');
    setDraft(previous => {
      const origin = previous ?? position;
      return clampDestination(origin[0] + direction.dx, origin[1] + direction.dy, z, halfSizes);
    });
  }
  async function apply() {
    if (!draft || blocked || !valid) return;
    setSaving(true);
    try {
      if (await move(draft)) {
        setDraft(null);
        setFeedback('Destination updated.');
      } else {
        setFeedback('The destination could not be saved. Check the workspace status and try again.');
      }
    } finally { setSaving(false); }
  }
  return <section className="destination-control" aria-labelledby="destination-title">
    <h3 id="destination-title">Placement destination</h3>
    <button type="button" className="destination-key-target" aria-disabled={blocked}
      aria-describedby="destination-help" aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown Enter Escape"
      onKeyDown={event => {
        if (blocked || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
        const direction = directions.find(item => item.key === event.key);
        if (!direction && event.key !== 'Enter' && event.key !== 'Escape') return;
        event.preventDefault();
        if (direction) nudge(direction);
        else if (event.key === 'Enter' && !event.repeat) void apply();
        else if (event.key === 'Escape') {setDraft(null);setFeedback('Draft discarded.');}
      }}>Adjust destination <span aria-hidden="true">↑ ↓ ← →</span></button>
    <p id="destination-help" className="workspace-help">Arrow keys move 2 cm. Enter applies. Esc discards.</p>
    <div className="destination-nudges" role="group" aria-label="Move destination by 2 centimetres">
      {directions.map(direction => <button key={direction.key} type="button" disabled={blocked}
        aria-label={`Move destination ${direction.label.toLowerCase()}`} onClick={() => nudge(direction)}>{direction.glyph}</button>)}
      <button type="button" disabled={blocked || !draft || !valid} onClick={() => void apply()}>{saving?'Saving…':'Apply'}</button>
      {draft && <button type="button" disabled={blocked} onClick={() => {setDraft(null);setFeedback('Draft discarded.');}}>Discard</button>}
    </div>
    <output className="workspace-mono" aria-label="Destination coordinates">
      {draft?'Draft · ':''}X {shown[0].toFixed(3)} m · Y {shown[1].toFixed(3)} m
    </output>
    <p className="workspace-help" role="status">{!valid?'Keep the destination at least 10 cm from the pickup object.':feedback}</p>
  </section>;
}
