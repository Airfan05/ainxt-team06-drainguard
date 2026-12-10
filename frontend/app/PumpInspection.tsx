"use client";

import { useEffect, useRef, useState } from "react";

export type InspectionAsset = {
  asset_id: string;
  status: string;
  source?: string;
  stale?: boolean;
  actual_flow_lpm?: number | null;
  expected_flow_lpm?: number | null;
  deficit_pct?: number | null;
  timestamp?: string;
};

type Props = {
  asset?: InspectionAsset | null;
};

const labels: Record<string, string> = {
  healthy: "NORMAL OPERATION",
  minor: "MINOR FLOW LOSS",
  major: "MAJOR FLOW LOSS",
  critical: "CRITICAL FLOW LOSS - IMMEDIATE REPAIR REQUIRED",
  unknown: "CONDITION UNVERIFIED",
  standby: "STANDBY",
  off: "PUMP OFF",
};

const notes: Record<string, string> = {
  healthy: "Performance is within the healthy band.",
  minor: "Flow is below the healthy band; watch the trend.",
  major:
    "Sustained flow loss illustrated; inspect the pump and discharge path. Cause not confirmed.",
  critical:
    "Severe flow loss. Immediate repair required; simulated backup support may be active.",
  unknown: "Sensor evidence is insufficient to confirm pump condition.",
  standby: "Standby asset; no pumped discharge illustrated.",
  off: "Pump reported off.",
};

const colors: Record<string, string> = {
  healthy: "#2ecc71",
  minor: "#e9a94d",
  major: "#e6483b",
  critical: "#ff5147",
};

const number = (v?: number | null, unit = "") =>
  v == null || !Number.isFinite(v) ? "—" : v.toFixed(1) + unit;

export default function PumpInspection({ asset }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [streaming, setStreaming] = useState(false);
  const status = asset?.status?.toLowerCase() || "unknown";
  const visible =
    !!asset && asset.source === "synthetic" && !asset.stale;
  const known = status !== "unknown" && asset?.actual_flow_lpm != null;
  const stopped = status === "standby" || status === "off";
  const flow = known ? Math.max(0, asset?.actual_flow_lpm ?? 0) : 0;
  const running = visible && known && !stopped && flow > 0;
  const color = colors[status] ?? "#a7b0b5";
  const id = asset?.asset_id || "—";

  // Draw a real-time, procedural inspection illustration. No external video is used.
  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (!visible || !el || !ctx) return;
    let frame = 0;
    const start = performance.now();
    const box = (x: number, y: number, w: number, h: number, fill: string | CanvasGradient) => {
      ctx.fillStyle = fill; ctx.fillRect(x, y, w, h);
    };
    const line = (points: number[][], color: string, width = 1) => {
      ctx.beginPath(); points.forEach(([x,y],i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
      ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineJoin = "round"; ctx.stroke();
    };
    const text = (s: string, x: number, y: number, c = "#e8eeee", size = 14) => {
      ctx.font = size + "px monospace"; ctx.fillStyle = c; ctx.fillText(s, x, y);
    };
    const draw = (now: number) => {
      const t = (now - start) / 1000;
      const wall = ctx.createLinearGradient(0,0,640,380);
      wall.addColorStop(0,"#687377"); wall.addColorStop(1,"#192226");
      box(0,0,640,380,wall);
      for(let x=0;x<640;x+=80) line([[x,40],[x,248]],"#293437",1);
      for(let y=48;y<250;y+=45) line([[0,y],[640,y]],"#354145",1);
      box(0,250,640,130,"#263034");
      line([[0,250],[640,250]],"#768386",2);
      // Concrete sump, side wall, water level and moving surface ripples.
      box(53,155,534,170,"#7b8587"); box(66,168,508,144,"#142326");
      const y = 250;
      const water = ctx.createLinearGradient(0,y,0,312);
      water.addColorStop(0,"#507e83"); water.addColorStop(1,"#183236");
      box(66,y,508,312-y,water);
      for(let i=0;i<5;i++) {
        const yy=y+5+i*10; const pts:number[][]=[];
        for(let x=67;x<575;x+=8) pts.push([x,yy+2*Math.sin(x/25-t*2+i)]);
        if(yy<311) line(pts,"#7fa5a74a",1);
      }
      // Visible inlet, outlet pipe, motor housing and cutaway impeller.
      line([[0,192],[132,192],[132,228]],"#a0aaab",20);
      line([[0,192],[132,192],[132,228]],"#31454a",12);
      if(running) for(let i=0;i<6;i++) {
        const p=(t*30+i*21)%125;
        line([[132,228+p*.42],[132,233+p*.42]],"#a0d4d0",3);
      }
      const pipe=[[310,252],[310,80],[640,80]];
      line(pipe,"#131d20",30); line(pipe,"#a8b2b3",24); line(pipe,"#354b50",13);
      if(running) for(let i=0;i<14;i++) {
        const p=(t*Math.max(12,flow*.9)+i*36)%502;
        const x=p<172?310:310+p-172, yy=p<172?252-p:80;
        box(x-2,yy-2,5,5,"#96e0d8");
      }
      const metal=ctx.createLinearGradient(250,0,370,0);
      metal.addColorStop(0,"#35474c");metal.addColorStop(.45,"#aab5b7");metal.addColorStop(1,"#425156");
      box(254,250,112,49,metal); box(280,187,60,78,metal);
      for(let i=0;i<5;i++) line([[280,198+i*10],[340,198+i*10]],"#415156",3);
      ctx.beginPath();ctx.arc(310,274,19,0,Math.PI*2);ctx.fillStyle="#19282c";ctx.fill();
      ctx.save();ctx.translate(310,274);ctx.rotate(running?t*5:0);
      for(let i=0;i<5;i++){ctx.rotate(Math.PI*2/5);line([[0,0],[7,-12],[13,-9]],color,4);}
      ctx.restore();
      box(454,109,104,63,"#354044");box(467,120,78,19,"#101b1e");
      box(473,126,6,6,color);line([[487,129],[535,129]],"#819395",2);
      line([[469,150],[544,150]],"#718085",2);
      // Camera-style scanlines and metadata. These are simulation labels.
      for(let i=0;i<380;i+=4)box(0,i,640,1,"#00000018");
      box(0,0,640,39,"#101719");box(0,334,640,46,"#101719");
      text("SIM / "+id,15,25,color,17);text("VIRTUAL INSPECTION",440,25,"#b7c3c6",13);
      text(labels[status]||labels.unknown,15,353,color,15);
      text(number(asset?.actual_flow_lpm," L/min"),510,353,"#e8eeee",13);
      text("ILLUSTRATIVE CUTAWAY / NOT LIVE CCTV",15,372,"#b7c3c6",12);
      if(!known){box(100,115,440,105,"#101719");text("SENSOR EVIDENCE UNAVAILABLE",145,160,"#e8eeee",20);text("Pump condition cannot be confirmed",174,188,"#a7b0b5",14);}
      frame=requestAnimationFrame(draw);
    };
    frame=requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  },[visible,known,running,flow,status,color,id,asset?.actual_flow_lpm]);

  // Convert the animated canvas into an actual local MediaStream when supported.
  useEffect(() => {
    setStreaming(false);
    const el=canvas.current, player=video.current;
    if(!visible || !el || !player || typeof el.captureStream!=="function") return;
    let stream: MediaStream | undefined;
    let active=true;
    try {
      stream=el.captureStream(24);
      player.srcObject=stream;
      void player.play().then(()=>{if(active)setStreaming(true);}).catch(()=>{});
    } catch { /* canvas remains visible as a fallback */ }
    return ()=>{active=false;stream?.getTracks().forEach(track=>track.stop());player.srcObject=null;};
  },[visible]);

  if (!visible) {
    return (
      <div role="status" style={{background:"#101719",padding:24,color:"#b7c3c6",textAlign:"center"}}>
        <strong>Inspection unavailable</strong>
        <p>{asset?.stale ? "Telemetry stale." : "Waiting for synthetic demo telemetry. No verified camera connected."}</p>
      </div>
    );
  }

  return <div style={{minWidth:0}}>
    <div style={{display:"flex",justifyContent:"space-between",flexWrap:"wrap",gap:6,marginBottom:8,fontSize:11}}>
      <strong style={{color:"#e9a94d"}}>SIMULATED CAMERA</strong><span>5G / LIVE CCTV NOT CONNECTED</span>
    </div>
    <div style={{position:"relative",aspectRatio:"640 / 380",overflow:"hidden",background:"#101719",border:"1px solid #454f51"}}>
      <canvas ref={canvas} width={640} height={380} style={{display:"block",width:"100%",height:"100%"}} aria-label="Animated simulated pump cutaway"/>
      <video ref={video} muted playsInline autoPlay aria-label="Simulated inspection video, not live CCTV" style={{position:"absolute",inset:0,width:"100%",height:"100%",objectFit:"contain",opacity:streaming?1:0,pointerEvents:"none"}}/>
    </div>
    <div style={{display:"flex",justifyContent:"space-between",flexWrap:"wrap",gap:8,marginTop:8,fontSize:12}}>
      <span>Flow: <strong>{number(asset?.actual_flow_lpm," L/min")}</strong></span>
      <span>Deficit: <strong style={{color}}>{number(asset?.deficit_pct,"%")}</strong></span>
    </div>
    <p style={{color,fontSize:12,margin:"8px 0"}}>{notes[status]||notes.unknown}</p>
    <small>Animated synthetic visualization driven by API status. Not evidence of physical condition or 5G performance.</small>
    {asset?.timestamp&&<small style={{display:"block",marginTop:5}}>Replay sample: {asset.timestamp}</small>}
  </div>;
}
