import * as T from 'three';
import {clamp} from 'driving-physics';
import {drawDriveMap} from 'drive-navigation';

const RIG={
  'actyon-2009':{shift:[.413,.914,-.016],shiftNode:'Gear grip',screen:[.763,.985,.046,.214,.12],wind:[.94,1.105,.61,.77],lamp:[1.88,.774,.68,-2.09,1.07,.74]},
  'avante-2026':{shift:[.48,.73,.022],screen:[.822,.932,.028,.252,.15],wind:[1.04,.995,.65,1.15],lamp:[2.07,.72,.74,-2.19,.83,.75]},
  'carnival-yp':{shift:[1.174,.788,-.038],screen:[1.254,1.02,.028,.143,.092],wind:[1.46,1.07,.70,.97],lamp:[2.23,.90,.76,-2.42,.99,.82]},
  'equus-2015':{steerParts:[18],steerAt:[.56,.848,-.402],shift:[.57,.785,.036],screen:[.754,1.004,.001,.208,.113],wind:[1.04,1.008,.66,1.14],doorParts:[27],hinge:[1.078,.79,-.785], lamp:[2.24,.745,.72,-2.40,.81,.74]},
  'grandeur-2026':{shift:[.922,.952,-.207],column:true,screen:[1.045,1.12,.01,.258,.10],wind:[1.22,1.035,.68,1.23],lamp:[2.32,.82,.74,-2.34,.87,.74]},
  'sorento-2025':{steerNode:'Object_154.001',steerAt:[.524,1.031,-.421],steerAxis:[.940,-.341,0],shift:[.412,.759,-.062],dial:true,screen:[.796,1.10,.008,.286,.125],wind:[1.112,1.15,.67,1.18],lamp:[2.025,.92,.743,-2.10,1.095,.76]},
  'wrangler-2024':{steerAt:[.020,1.191,-.377],steerAxis:[.931,-.364,0],shift:[.151,.930,.047],shiftNode:'wrang_shifter_A.001',pedalNode:'wrang_brakepedal.001',gasNode:'wrang_gaspedal.001',screen:[.341,1.272,.113,.238,.138],wind:[.458,1.303,.53,.48],doorPattern:/^wrang_door(glass)?_FL\./,hinge:[.367,.9,-.721],lamp:[1.643,.963,.474,-1.798,1.023,.712]},
  'spark-2015':{steerAxis:[.955,-.296,0],shift:[.282,.652,.012],screen:[.49,.804,.004,.15,.095],wind:[.777,.94,.54,.99],lamp:[1.48,.708,.58,-1.57,1.037,.60]},
  'damas-2019':{steerAt:[1.056,1.111,-.331],steerAxis:[.647,-.762,0],shift:[.822,.779,.071],screen:[1.12,1.045,.045,.135,.092],wind:[1.327,1.075,.56,.49],lamp:[1.69,.94,.49,-1.70,.788,.59]},
  'camaro-2021':{steerAt:[.281,.899,-.384],steerAxis:[.946,-.323,0],shift:[.37,.666,.00],screen:[.408,.849,0,.158,.093],wind:[.795,.893,.66,1.68],lamp:[2.153,.728,.684,-2.21,.824,.71]}
};
const X=new T.Vector3(1,0,0),Y=new T.Vector3(0,1,0);
const v=(x,y,z)=>new T.Vector3(x,y,z);
const vec=a=>new T.Vector3().fromArray(a);

function solid(parent,geometry,material,position){
  const mesh=new T.Mesh(geometry,material);
  if(position)mesh.position.copy(position);
  parent.add(mesh);mesh.userData.driveVehicle=true;
  return mesh;
}
function link(parent,radius,material){
  return solid(parent,new T.CylinderGeometry(radius*.91,radius,1,10),material);
}
function aim(mesh,start,end,thickness=1){
  const d=end.clone().sub(start);
  mesh.position.copy(start).lerp(end,.5);mesh.quaternion.setFromUnitVectors(Y,d.clone().normalize());
  mesh.scale.set(thickness,d.length(),thickness);
}
function bind(root,objects,origin){
  if(!objects.length)return null;
  const pivot=new T.Group();pivot.position.copy(origin);root.add(pivot);root.updateMatrixWorld(true);
  for(const child of objects)pivot.attach(child);
  return pivot;
}
function byName(root,name){return name?root.getObjectByName(name):null;}
function boxCenter(root,node){
  return root.worldToLocal(new T.Box3().setFromObject(node).getCenter(new T.Vector3()));
}

// Triangle ranges were verified against the published GLBs. The cabin
// keeps every other triangle and the steering hub is drawn only once.
const STEERING_TRIANGLES = {"damas-2019":{"Object_18.001":[[0,5848]]},"camaro-2021":{"Object_139.001":[[4221,6239]],"Object_70.001":[[2318,2382],[2416,2755],[2785,2792],[2804,2821],[2827,2869],[2887,2895],[2923,4430]]}};

function detachWheelMeshes(root, id) {
  const parts=[];
  for(const [name,ranges] of Object.entries(STEERING_TRIANGLES[id]||{})){
    const mesh=byName(root,name)?.children.find(child=>child.isMesh);
    const geometry=mesh?.geometry, original=geometry?.index?.array;
    if(!original || ranges.at(-1)[1]*3>original.length)continue;
    const attached=[], cabin=[];
    let range=0;
    for(let i=0;i<original.length;i+=3){
      const triangle=i/3;
      while(range<ranges.length&&triangle>=ranges[range][1])range++;
      const slice=range<ranges.length&&triangle>=ranges[range][0]?attached:cabin;
      slice.push(original[i],original[i+1],original[i+2]);
    }
    const wheelGeometry=new T.BufferGeometry();
    for(const [name,attr] of Object.entries(geometry.attributes))wheelGeometry.setAttribute(name,attr);
    const makeIndex=indices=>new T.BufferAttribute(new original.constructor(indices),1);
    wheelGeometry.setIndex(makeIndex(attached));
    geometry.setIndex(makeIndex(cabin));
    const part=new T.Mesh(wheelGeometry,mesh.material);
    part.castShadow=mesh.castShadow;part.receiveShadow=mesh.receiveShadow;
    part.userData={...mesh.userData};
    mesh.parent.add(part);parts.push(part);
  }
  return parts;
}

function makeWheel(root,center,radius,soft,trim){
  const pivot=new T.Group();pivot.position.copy(center);root.add(pivot);
  const rim=solid(pivot,new T.TorusGeometry(radius,.018,10,44),soft);
  rim.rotation.y=Math.PI/2;
  solid(pivot,new T.BoxGeometry(.063,.108,radius*1.36),soft,v(-.005,0,0));
  solid(pivot,new T.BoxGeometry(.060,.068,.085),trim,v(-.04,-.008,0));
  solid(pivot,new T.BoxGeometry(.045,radius*.67,.05),soft,v(.005,-radius*.49,0));
  return pivot;
}

function makeHand(root,cloth,skin,side){
  const upper=link(root,.053,cloth),forearm=link(root,.043,cloth),cuff=link(root,.037,cloth);
  const hand=new T.Group();root.add(hand);
  const palm=solid(hand,new T.SphereGeometry(.045,12,8),skin,v(.011,0,0));palm.scale.set(1.03,.68,.71);
  const fingers=[];
  for(let i=0;i<4;i++){
    const finger=solid(hand,new T.CapsuleGeometry(.0095,.037-i*.004,3,7),skin,v(.03,(i-1.5)*.014,.023*side));
    finger.rotateZ(-1.15);finger.rotateX(side*.46);fingers.push(finger);
  }
  const thumb=solid(hand,new T.CapsuleGeometry(.012,.023,3,8),skin,v(.013,.026,-side*.024));
  thumb.rotateZ(.75);thumb.rotateX(side*.38);
  function pose(shoulder,elbow,target,twist=0){
    const delta=target.clone().sub(elbow).normalize(),wrist=target.clone().addScaledVector(delta,-.042);
    aim(upper,shoulder,elbow);aim(forearm,elbow,wrist);aim(cuff,wrist.clone().addScaledVector(delta,-.045),wrist);
    hand.position.copy(wrist);hand.quaternion.setFromUnitVectors(X,delta);hand.rotateX(twist);
  }
  return {pose};
}
function makePedal(root,origin,size,soft,trim,node,bottom=false){
  if(node)return bind(root,[node],origin);
  const pivot=new T.Group();pivot.position.copy(origin);root.add(pivot);
  const end=v(-.045,bottom?.132:-.132,0);
  aim(link(pivot,.010,trim),v(0,0,0),end);
  const face=solid(pivot,new T.BoxGeometry(.022,size*.82,size),soft,end);
  face.rotation.z=-.34;
  for(const y of [-.019,0,.019])solid(face,new T.BoxGeometry(.006,.004,size*.74),trim,v(-.013,y,0));
  return pivot;
}
function plainPanel(root,placement,width,height,canvas){
  const texture=new T.CanvasTexture(canvas);texture.colorSpace=T.SRGBColorSpace;
  const geometry=new T.PlaneGeometry(width,height);
  const screen=solid(root,geometry,new T.MeshBasicMaterial({map:texture,side:T.DoubleSide,toneMapped:false}),placement);
  screen.rotation.y=-Math.PI/2;
  return {screen,texture};
}

function createLamps(root,dims,config){
  const [fx,fy,fz,rx,ry,rz]=config.lamp||[dims.length*.46,dims.height*.52,dims.width*.35,-dims.length*.47,dims.height*.55,dims.width*.38];
  const front=[],rear=[],blink=[],spots=[],brakeLamps=[],reverses=[];
  function lens(position,color,size){
    const lens=solid(root,new T.SphereGeometry(1,12,8),new T.MeshBasicMaterial({color,toneMapped:false}),position);
    lens.scale.set(.017,size[0],size[1]);lens.visible=false;
    return lens;
  }
  for(const side of [-1,1]){
    const spot=new T.SpotLight('#fff1c9',0,83,.33,.56,1.45);
    spot.position.set(fx+.13,fy,fz*side);spot.target.position.set(fx+21,.079,fz*side);
    root.add(spot,spot.target);spots.push(spot);
    front.push(lens(v(fx,fy,fz*side),'#fdf0cc',[.028,.064]));
    rear.push(lens(v(rx,ry,rz*side),'#f52d3a',[.025,.065]));
    brakeLamps.push(lens(v(rx-.012,ry+.03,rz*side),'#ff2c33',[.041,.075]));
    reverses.push(lens(v(rx-.012,ry-.041,(rz-.077)*side),'#f3f2dd',[.018,.031]));
    blink.push([lens(v(fx+.005,fy-.049,(fz+.068)*side),'#ffb740',[.022,.053]),
      lens(v(rx-.012,ry-.028,(rz+.057)*side),'#ffb740',[.023,.043])]);
  }
  const brakeLight=new T.PointLight('#ff2738',0,5,1.5);brakeLight.position.set(rx-.32,ry*.67,0);root.add(brakeLight);
  return (s,time)=>{
    const low=s.lights>0,high=s.lights===2,stopping=s.brake>.09,flashing=Math.floor(time*2.8)%2===0;
    spots.forEach(l=>{l.intensity=low?(high?520:230):0;l.distance=high?105:68;l.angle=high?.31:.35;l.target.position.y=high?fy*.72:.075;});
    front.forEach(l=>{l.visible=low;});rear.forEach(l=>{l.visible=low;});
    brakeLamps.forEach(l=>{l.visible=stopping;});
    reverses.forEach(l=>{l.visible=s.gear==='R';});
    blink.forEach((lamps,i)=>lamps.forEach(l=>{l.visible=flashing&&(s.signal===3||s.signal===i+1);}));
    brakeLight.intensity=stopping?5:0;
  };
}

export function addCockpit(root,id,dimensions,trim){
  const authored=byName(root,'vehicle')?.userData?.autoverseCockpit;
  const config={...RIG[id],...authored},eye=root.userData.driverEye;
  root.updateMatrixWorld(true);
  const soft=new T.MeshStandardMaterial({color:'#222628',roughness:.86});
  const trimMat=new T.MeshStandardMaterial({color:'#5d6267',roughness:.53,metalness:.27});
  const cloth=new T.MeshStandardMaterial({color:'#33474d',roughness:.92});
  const skin=new T.MeshStandardMaterial({color:'#bc8869',roughness:.82});
  const namedWheel=byName(root,'steering_wheel'),steerNode=byName(root,config.steerNode),cabin=byName(root,'cabin');
  const steerAt=config.steerAt?vec(config.steerAt):namedWheel?root.worldToLocal(namedWheel.getWorldPosition(new T.Vector3())):v(eye.x+.43,eye.y-.29,eye.z);
  const wheelPieces=config.steerParts?.map(i=>cabin?.children[i]).filter(Boolean)||[];
  const parts=namedWheel?[namedWheel]:steerNode?[steerNode]:[...wheelPieces,...detachWheelMeshes(root,id)];
  const wheel=bind(root,parts,steerAt)||makeWheel(root,steerAt,.158,soft,trimMat);
  wheel.name='drive_steering_pivot';
  const wheelBase=wheel.quaternion.clone(), wheelTurn=new T.Quaternion();
  const wheelAxis=config.steerAxis?vec(config.steerAxis).normalize():X;
  const radius=parts.length?clamp(new T.Box3().setFromObject(wheel).getSize(v(0,0,0)).z*.45,.133,.195):.151;
  const shiftOrigin=config.shift?vec(config.shift):v(steerAt.x-.10,steerAt.y-.235,0);
  const shifterNode=byName(root,config.shiftNode);
  const selector=bind(root,shifterNode?[shifterNode]:[],shiftOrigin.clone().add(v(0,-.07,0)))||new T.Group();
  if(!selector.parent){
    selector.position.copy(shiftOrigin).add(v(0,-.074,0));root.add(selector);
    if(config.dial){
      solid(selector,new T.CylinderGeometry(.029,.032,.016,24),trimMat,v(0,.069,0));
      solid(selector,new T.BoxGeometry(.015,.005,.004),soft,v(.008,.079,0));
    }else if(config.column){
      aim(link(selector,.009,soft),v(0,.065,-.036),v(0,.074,.006));
      solid(selector,new T.CapsuleGeometry(.013,.039,4,10),trimMat,v(0,.075,.018)).rotateX(Math.PI/2);
    }else{
      aim(link(selector,.010,trimMat),v(0,0,0),v(-.01,.068,0));
      solid(selector,new T.CapsuleGeometry(.026,.019,4,10),soft,v(-.01,.075,0)).rotateZ(-.21);
      solid(selector,new T.SphereGeometry(.022,12,8),trimMat,v(-.01,.094,0)).scale.y=.25;
    }
  }
  const left=makeHand(root,cloth,skin,-1),right=makeHand(root,cloth,skin,1);
  const brakeAt=v(steerAt.x+.34,steerAt.y-.29,eye.z-.055);
  const brakeNode=byName(root,config.pedalNode),gasNode=byName(root,config.gasNode);
  if(brakeNode)brakeAt.copy(boxCenter(root,brakeNode)).y+=.07;
  const brake=makePedal(root,brakeAt,.095,soft,trimMat,brakeNode);
  const gasAt=gasNode?boxCenter(root,gasNode).add(v(0,-.067,0)):brakeAt.clone().add(v(0,-.25,.126));
  const gas=makePedal(root,gasAt,.062,soft,trimMat,gasNode,true);
  const clutch=trim.transmission==='MT'?makePedal(root,brakeAt.clone().add(v(0,0,-.115)),.077,soft,trimMat,null):null;

  const instrumentCanvas=document.createElement('canvas');instrumentCanvas.width=288;instrumentCanvas.height=175;
  const meter=instrumentCanvas.getContext('2d');
  const screenData=config.screen||[steerAt.x+.16,steerAt.y-.03,0,.17,.112];
  const nav=plainPanel(root,vec(screenData.slice(0,3)),screenData[3],screenData[4],instrumentCanvas);
  nav.screen.visible=false;
  const clusterCanvas=document.createElement('canvas');clusterCanvas.width=256;clusterCanvas.height=72;
  const cluster=clusterCanvas.getContext('2d');
  const needleSpeed=byName(root,'wrang_needle_speedo.001'),needleTacho=byName(root,'wrang_needle_tacho.001');
  const clusterAt=config.cluster?vec(config.cluster):id==='actyon-2009'?v(.681,1.029,-.344):id==='equus-2015'?v(.859,.94,-.403):
    id==='camaro-2021'?v(.505,.907,-.390):id==='damas-2019'?v(1.103,1.146,-.315):steerAt.clone().add(v(.074,.117,0));
  const clusterPanel=plainPanel(root,clusterAt,id==='damas-2019'?.115:.121,.034,clusterCanvas);
  clusterPanel.screen.visible=false;
  const dashSpeed=needleSpeed?bind(root,[needleSpeed],boxCenter(root,needleSpeed).add(v(0,-.017,0))):null;
  const dashRPM=needleTacho?bind(root,[needleTacho],boxCenter(root,needleTacho).add(v(0,-.017,0))):null;

  const materialWiper=new T.MeshStandardMaterial({color:'#171d20',roughness:.81});
  const [cowlX,cowlY,windWidth,slope]=config.wind||[steerAt.x+.43,steerAt.y+.03,dimensions.width*.34,.85];
  const wipers=[];
  for(const [z,size] of [[-windWidth*.66,windWidth*.85],[windWidth*.12,windWidth*.85]]){
    const foot=v(cowlX-.019,cowlY+.012,z);
    wipers.push({foot,size,arm:link(root,.009,materialWiper),blade:link(root,.014,materialWiper)});
  }
  if(id==='wrangler-2024'){
    for(const n of root.getObjectByName('exterior')?.children||[])if(/^wrang_wipers\./.test(n.name))n.visible=false;
  }
  const lampTick=createLamps(root,dimensions,config);
  const doorObjects=[];
  const exterior=byName(root,'exterior');
  const doorNode=byName(root,config.doorNode);
  if(doorNode)doorObjects.push(doorNode);
  else if(config.doorParts)for(const index of config.doorParts){const mesh=exterior?.children[index];if(mesh)doorObjects.push(mesh);}
  if(config.doorPattern)exterior?.children.forEach(item=>{if(config.doorPattern.test(item.name))doorObjects.push(item);});
  const door=config.hinge?bind(root,doorObjects,vec(config.hinge)):null;
  const cockpitProps=[left,right];
  const across=v(0,0,1),up=across.clone().cross(wheelAxis).normalize();
  const handAt=side=>{
    const angle=Math.PI*side*.30;
    return up.clone().multiplyScalar(Math.cos(angle)*radius)
      .addScaledVector(across,Math.sin(angle)*radius).applyQuaternion(wheelTurn)
      .addScaledVector(wheelAxis,-.025).add(steerAt);
  };
  let lastSerial=-1,reach=2,visualGear=0,visualSteer=0,visualDoor=0,wiperPhase=0,seenSweep=0;
  function update(s,dt,time,{inside,occupant,doorOpen,wiper,controlsAim}){
    visualSteer+=(-s.steer*1.34-visualSteer)*(1-Math.exp(-dt*15));
    wheelTurn.setFromAxisAngle(wheelAxis,visualSteer);
    wheel.quaternion.copy(wheelBase).multiply(wheelTurn);
    if(lastSerial!==s.shiftSerial){if(lastSerial>=0)reach=0;lastSerial=s.shiftSerial;}
    const selectTarget=s.gear==='P'?-1:s.gear==='R'?-.46:s.gear==='N'?.06:s.manual?(s.driveGear%2?-.24:.62):.85;
    const reachBlend=reach<.25?reach/.25:reach<.51?1:Math.max(0,1-(reach-.51)/.28);
    if(reach>=.22)visualGear+=(selectTarget-visualGear)*(1-Math.exp(-dt*20));
    if(config.dial)selector.rotation.y=-visualGear*.5;else selector.rotation.z=visualGear*.39;
    reach+=dt;

    const shoulder=eye.clone().add(v(-.27,-.23,0));
    for(let i=0;i<2;i++){
      const side=i===0?-1:1;
      const grip=handAt(side);
      if(i===1){
        const move=shiftOrigin.clone().add(v(-Math.sin(selector.rotation.z)*.075-.023,.018,0));
        if(controlsAim)move.copy(controlsAim);
        grip.lerp(move,controlsAim?.65:reachBlend);
      }
      const a=shoulder.clone().add(v(0,0,side*.161));
      const elbow=a.clone().lerp(grip,.49).add(v(-.040,-.118,side*.092));
      cockpitProps[i].pose(a,elbow,grip,side*(.28+Math.abs(visualSteer)*.27));
    }
    brake.rotation.z=-s.brake*.47;gas.rotation.z=s.throttle*.38;
    if(clutch)clutch.rotation.z=-s.clutch*.47;
    if(wiper===0&&!seenSweep)wiperPhase=0;
    else wiperPhase+=dt*(wiper===2?4.4:wiper===1?2.6:3.2);
    const cycle=wiperPhase%(Math.PI*2);
    seenSweep=cycle>.04&&wiper!==0||seenSweep&&cycle>.08&&wiperPhase<Math.PI*2;
    const phase=wiper===0&&!seenSweep?0:(1-Math.cos(cycle))*.5;
    for(const [i,{foot,size,arm,blade}] of wipers.entries()){
      const angle=.15+phase*(i===0?1.66:1.41);
      const dir=v(-slope*Math.sin(angle),Math.sin(angle),Math.cos(angle)).normalize();
      const pivot=foot.clone().addScaledVector(dir,size*.80);
      const bladeDir=dir.clone().add(v(-slope*.03,.03,.04)).normalize();
      aim(arm,foot,pivot);aim(blade,pivot.clone().addScaledVector(bladeDir,-size*.27),pivot.clone().addScaledVector(bladeDir,size*.24));
    }
    lampTick(s,time);
    visualDoor+=((doorOpen?1:0)-visualDoor)*(1-Math.exp(-dt*10));
    if(door)door.rotation.y=visualDoor*-1.02;
    nav.screen.visible=inside&&s.engine;
    clusterPanel.screen.visible=inside&&(s.engine||s.starter>0)&&!dashSpeed;
    if(dashSpeed)dashSpeed.rotation.x=-clamp(Math.abs(s.speed)*3.6/180,0,1)*3.5;
    if(dashRPM)dashRPM.rotation.x=-clamp(s.rpm/trim.redline,0,1)*3.5;
    if(!occupant){for(const node of root.children)if(node.userData.driverBody)node.visible=false;}
  }
  const avatarNodes=root.children.filter(node=>node.material===cloth||node.isGroup&&node.children.some(c=>c.material===skin));
  avatarNodes.forEach(node=>{node.userData.driverBody=true;});
  function updateDisplay(pose,route,view){
    avatarNodes.forEach(node=>{node.visible=view;});
    if(nav.screen.visible){
      drawDriveMap(meter,pose,route);
      nav.texture.needsUpdate=true;
    }
    if(clusterPanel.screen.visible){
      cluster.fillStyle='#101a20';cluster.fillRect(0,0,256,72);
      cluster.fillStyle='#d0eee6';cluster.font='bold 38px system-ui, sans-serif';cluster.fillText(Math.round(Math.abs(pose.speed)*3.6),8,44);
      cluster.font='18px system-ui, sans-serif';cluster.fillText('km/h',87,43);cluster.fillText(pose.gear,229,43);
      cluster.fillStyle='#4d8079';cluster.fillRect(8,60,238,6);
      cluster.fillStyle='#9bdfc5';cluster.fillRect(8,60,238*clamp(pose.rpm/trim.redline,0,1),6);
      clusterPanel.texture.needsUpdate=true;
    }
  }
  return {update,updateDisplay,shifter:selector,door,brake,gas,nav,steerAt};
}

export function createWalker(){
  const group=new T.Group();
  const cloth=new T.MeshStandardMaterial({color:'#33474d',roughness:.88}),pants=new T.MeshStandardMaterial({color:'#283235',roughness:.89}),
    skin=new T.MeshStandardMaterial({color:'#bc8869',roughness:.9}),sole=new T.MeshStandardMaterial({color:'#1a1e20'});
  const head=solid(group,new T.SphereGeometry(.114,16,12),skin,v(0,1.65,0));head.scale.set(.93,1.20,.86);
  const torso=solid(group,new T.CapsuleGeometry(.175,.32,5,12),cloth,v(0,1.19,0));torso.scale.set(.67,1,.95);
  const legs=[],arms=[];
  for(const side of [-1,1]){
    const leg=new T.Group();leg.position.set(0,.90,side*.103);group.add(leg);legs.push(leg);
    solid(leg,new T.CapsuleGeometry(.078,.62,5,10),pants,v(0,-.43,0));solid(leg,new T.BoxGeometry(.24,.105,.14),sole,v(.054,-.85,0));
    const arm=new T.Group();arm.position.set(0,1.36,side*.19);group.add(arm);arms.push(arm);
    solid(arm,new T.CapsuleGeometry(.058,.442,4,10),cloth,v(0,-.224,side*.027));solid(arm,new T.SphereGeometry(.054,10,8),skin,v(0,-.486,side*.033));
  }
  return {group,step(t,walking){
    for(let i=0;i<2;i++){
      const angle=walking?Math.sin(t*10+i*Math.PI)*.47:0;
      legs[i].rotation.z=angle;arms[i].rotation.z=-angle*.75;
    }
  }};
}
