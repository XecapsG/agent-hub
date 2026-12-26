// How the helper moves and where she fits. No page knowledge here: only numbers, and one callback that draws.
import {fly,jelly} from "./touch.js";

const NEAR=2,APART=8;
export const within=(n,low,high)=>Math.max(low,Math.min(n,Math.max(low,high)));
const shared=(a,b)=>Math.max(0,Math.min(a.r,b.r)-Math.max(a.l,b.l))*Math.max(0,Math.min(a.b,b.b)-Math.max(a.t,b.t));
export const meets=(a,b,gap=0)=>shared({l:a.l-gap,t:a.t-gap,r:a.r+gap,b:a.b+gap},b)>0;
export const rect=(x,y,w,h)=>({l:x,t:y,r:x+w,b:y+h});

// The free place nearest to the wanted one for her and the name above her head. Each wall has a weight: what it costs to
// cover it.
export function findRoom(want,{girl:{w,h},top},walls,area){
  const low={x:Math.ceil(area.l),y:Math.ceil(area.t+top)},high={x:Math.max(low.x,Math.floor(area.r-w)),y:Math.max(low.y,Math.floor(area.b-h))};
  const xs=[within(want.x,low.x,high.x)],ys=[within(want.y,low.y,high.y)];
  for(const wall of walls){
    xs.push(wall.l-APART-w,wall.r+APART);
    ys.push(wall.t-APART-h,wall.b+APART+top);
  }
  // Rows of buttons share their edges.
  const sorted=(list,axis)=>[...new Set(list.map(Math.round))].filter(n=>n>=low[axis]&&n<=high[axis]).sort((a,b)=>Math.abs(a-want[axis])-Math.abs(b-want[axis]));
  const across=sorted(xs,"x"),down=sorted(ys,"y");
  let best=null;
  for(const x of across){
    if(best&&(x-want.x)**2>=best.cost)break;
    const hitX=walls.filter(wall=>wall.l<x+w&&wall.r>x);
    for(const y of down){
      let cost=(x-want.x)**2+(y-want.y)**2;
      if(best&&cost>=best.cost)break;
      const body=rect(x,y-top,w,h+top);
      for(const wall of hitX){
        const hit=shared(body,wall);
        // Covering less of a long row frees nothing, so she does not shuffle about for it.
        if(hit){
          cost+=wall.weight+(wall.weight<1e7?0:hit);
          if(best&&cost>=best.cost)break;
        }
      }
      if(!best||cost<best.cost)best={x,y,cost};
    }
  }
  return best;
}
// The place of a box beside her, a short line or the board with all chats: on the first side if it covers nothing there.
export function next({w,h},her,walls,area,first="above"){
  const middle=(her.l+her.r-w)/2,high=her.t+8;
  const sides={above:[middle,her.t-h-NEAR],left:[her.l-w-NEAR,high],right:[her.r+NEAR,high],below:[middle,her.b+NEAR]};
  const spots=[sides[first],...Object.values(sides)].map(([x,y])=>rect(within(x,area.l,area.r-w),within(y,area.t,area.b-h),w,h));
  const cost=spot=>shared(spot,her)*4+walls.reduce((sum,wall)=>sum+shared(spot,wall),0);
  return spots.reduce((a,b)=>cost(b)<cost(a)?b:a);
}

// She follows the pointer closely, swings below it and lands with a small bounce. A finger squeezes her, and a throw
// carries her on: the numbers of both are in touch.js. At rest nothing runs.
const calm=matchMedia("(prefers-reduced-motion:reduce)");
export function spring(draw){
  const at={x:0,y:0,turn:0,press:0},speed={x:0,y:0,turn:0},goal={x:0,y:0},soft=jelly();
  let held=false,falling=false,flight=null,frame=0,last=0;
  const pull=(key,to,force,brake,dt)=>{
    speed[key]+=((to-at[key])*force-speed[key]*brake)*dt;
    at[key]+=speed[key]*dt;
  };
  function arrive(){
    falling=false;
    Object.assign(at,goal,{turn:0});
    Object.assign(speed,{x:0,y:0,turn:0});
  }
  function stop(){
    cancelAnimationFrame(frame);
    frame=0;at.press=0;arrive();draw(at,false);
  }
  // A throw ends where she is at this moment.
  function land(){
    const own=flight;
    flight=null;
    Object.assign(goal,{x:Math.round(at.x),y:Math.round(at.y)});
    Object.assign(speed,{x:0,y:0});
    return own;
  }
  function soar(gone){
    const {body,box,way,areas}=flight,{hit,rest}=fly(box,way,gone,areas);
    Object.assign(at,{x:box.x-body.x,y:box.y-body.y});
    Object.assign(speed,way);
    if(hit>200){soft.push(Math.min(2.6,hit/700));flight.hit=Math.max(flight.hit,hit);flight.bump?.(hit);}
    if(rest){const {hit:hardest,landed}=land();landed(hardest);}
  }
  function step(time){
    // Asked for again at the end. Whatever fails on the way, the next pull starts her anew.
    frame=0;
    // A slow page takes several small steps, so the spring never overshoots wildly.
    const gone=within((time-last)/1000,0,.064),steps=Math.max(1,Math.ceil(gone/.008)),[force,brake]=held?[1500,68]:[250,24];
    last=time;
    if(flight)soar(gone);
    for(let n=0;n<steps;n++){
      const dt=gone/steps;
      if(!flight){pull("x",goal.x,force,brake,dt);pull("y",goal.y,force,brake,dt);}
      // Her feet trail behind.
      pull("turn",within(speed.x*(held||flight?.013:.006),-18,18),150,8,dt);
    }
    const far=Math.hypot(goal.x-at.x,goal.y-at.y);
    if(falling&&!held&&far<5){falling=false;soft.push(2.2);}
    at.press=soft.step(gone);
    if(!held&&!flight&&soft.still&&far<.4&&Math.hypot(speed.x,speed.y)<6&&Math.abs(at.turn)+Math.abs(speed.turn)/9<.25)return stop();
    draw(at,true);
    frame||=requestAnimationFrame(step);
  }
  function run(){
    if(calm.matches||document.hidden)return held?(Object.assign(at,goal),draw(at,true)):stop();
    if(!frame){last=performance.now();frame=requestAnimationFrame(step);}
    draw(at,true);
  }
  return {at,goal,
    to(x,y,jump){
      if(goal.x===x&&goal.y===y&&!jump)return;
      Object.assign(goal,{x,y});
      if(!jump)return run();
      arrive();draw(at,!!frame);
    },
    hold(){held=true;run();},
    drop(){held=false;falling=true;run();},
    // How deep a finger presses her, 0 when it lets go. The first part shows in the same moment.
    squeeze(depth){
      if(calm.matches||!depth&&soft.still)return;
      soft.press(depth);at.press=soft.step(0);run();
    },
    // way is her speed, body what must stay inside the areas, measured from her place. bump() hears every hit,
    // landed() the hardest of them.
    throw({way,body,areas,bump,landed}){
      held=falling=false;
      flight={way,body,areas,bump,landed,hit:0,box:{...body,x:at.x+body.x,y:at.y+body.y}};
      run();
    },
    flying:()=>!!flight,
    // A hand in the air stops her right there.
    caught:()=>!!flight&&!!land()};
}
