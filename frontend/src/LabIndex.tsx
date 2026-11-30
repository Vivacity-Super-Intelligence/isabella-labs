import './labIndex.css';

export default function LabIndex({openRobotics,openWorlds}:{openRobotics:()=>void;openWorlds:()=>void}){
 return <section className="lab-index" aria-labelledby="lab-index-title">
  <div className="lab-index-hero"><p>VIVACITY</p><h1 id="lab-index-title">Choose a world.<br/><span>Test what happens.</span></h1><span>Start with a real simulation, change one meaningful condition, and inspect the outcome.</span></div>
  <div className="lab-index-cases">
   <article className="lab-index-case lab-index-case-robotics"><div className="lab-index-number">01 / ROBOTICS</div><div><h2>A package loses its grip.</h2><p>Enter a robotic workcell. Watch a contact failure, change the gripper force, and compare independently executed runs.</p><div className="lab-index-facts"><span>Physical interaction</span><span>Independent trials</span><span>Recorded replay</span></div><button onClick={openRobotics}>Open robotics lab <span aria-hidden="true">↗</span></button></div><aside className="lab-index-visual"><img src="/vivacity/isabella-scene-poster.webp" alt="Recorded robotic handling workcell"/><span>RECORDED SIMULATION</span></aside></article>
  </div>
  <div className="lab-index-foot"><p>Change the world, change the condition, then test again.</p><button onClick={openWorlds}>Explore robotic worlds <span aria-hidden="true">↗</span></button></div>
 </section>;
}
