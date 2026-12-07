import * as T from 'three';

const components = {5120:Int8Array,5121:Uint8Array,5122:Int16Array,5123:Uint16Array,5125:Uint32Array,5126:Float32Array};
const widths = {SCALAR:1,VEC2:2,VEC3:3,VEC4:4};
const names = {POSITION:'position',NORMAL:'normal',TANGENT:'tangent',COLOR_0:'color',TEXCOORD_0:'uv',TEXCOORD_1:'uv1'};
const wrapping = {33071:T.ClampToEdgeWrapping,33648:T.MirroredRepeatWrapping,10497:T.RepeatWrapping};
const filters = {9728:T.NearestFilter,9729:T.LinearFilter,9984:T.NearestMipmapNearestFilter,9985:T.LinearMipmapNearestFilter,9986:T.NearestMipmapLinearFilter,9987:T.LinearMipmapLinearFilter};

function embeddedUrl(view, base, buffer, mime) {
  return URL.createObjectURL(new Blob([new Uint8Array(buffer,base+(view.byteOffset||0),view.byteLength)],{type:mime}));
}

const BODY_PAINT={
  'wrangler-2024':new Set([3,40]),
  'sorento-2025':new Set([16]),
  'damas-2019':new Set([6]),
  'camaro-2021':new Set([14])
};

export async function parseCarBuffer(buffer) {
  const magic = new DataView(buffer);
  if (magic.getUint32(0,true)!==0x46546c67 || magic.getUint32(4,true)!==2 || magic.getUint32(8,true)!==buffer.byteLength) {
    throw new Error('GLB 2.0 차량 파일을 읽을 수 없습니다.');
  }
  const jsonSize=magic.getUint32(12,true), base=28+jsonSize;
  const gltf=JSON.parse(new TextDecoder().decode(new Uint8Array(buffer,20,jsonSize)));
  if (magic.getUint32(24+jsonSize,true)!==0x004e4942 || gltf.extensionsRequired?.length) {
    throw new Error('차량 GLB의 바이너리 형식이 지원되지 않습니다.');
  }

  const modelId=gltf.nodes.find(node=>node.name==='vehicle')?.extras?.model_id;
  const paint=BODY_PAINT[modelId];
  const accessors = new Map(), bitmaps = new Map(), textures = new Map(), materials = new Map();
  function attribute(id) {
    if(accessors.has(id))return accessors.get(id);
    const a=gltf.accessors[id], v=gltf.bufferViews[a.bufferView], Type=components[a.componentType], size=widths[a.type], start=base+(v.byteOffset||0)+(a.byteOffset||0);
    const packed=size*Type.BYTES_PER_ELEMENT, stride=v.byteStride||packed;
    let array;
    if(stride===packed)array=new Type(buffer,start,a.count*size);
    else{
      array=new Type(a.count*size);
      for(let i=0;i<a.count;i++)array.set(new Type(buffer,start+i*stride,size),i*size);
    }
    const attr=new T.BufferAttribute(array,size,a.normalized===true);
    accessors.set(id,attr);
    return attr;
  }
  function bitmap(index){
    if(!bitmaps.has(index)){
      const image=gltf.images[index], url=embeddedUrl(gltf.bufferViews[image.bufferView],base,buffer,image.mimeType);
      bitmaps.set(index,new Promise((resolve,reject)=>{
        const element=new Image();
        element.onload=()=>{URL.revokeObjectURL(url);resolve(element);};
        element.onerror=()=>{URL.revokeObjectURL(url);reject(new Error('차량 텍스처를 읽을 수 없습니다.'));};
        element.src=url;
      }));
    }
    return bitmaps.get(index);
  }
  function texture(info,color=false){
    if(!info)return undefined;
    const key=JSON.stringify([info.index,info.texCoord,info.extensions,color]);
    if(textures.has(key))return textures.get(key);
    const record=gltf.textures[info.index], sampler=gltf.samplers?.[record.sampler]||{}, tex=new T.Texture();
    tex.name=record.name||'';
    tex.flipY=false;
    tex.colorSpace=color?T.SRGBColorSpace:T.NoColorSpace;
    tex.wrapS=wrapping[sampler.wrapS]||T.RepeatWrapping;
    tex.wrapT=wrapping[sampler.wrapT]||T.RepeatWrapping;
    tex.minFilter=filters[sampler.minFilter]||T.LinearMipmapLinearFilter;
    tex.magFilter=filters[sampler.magFilter]||T.LinearFilter;
    tex.anisotropy=4;
    const transform=info.extensions?.KHR_texture_transform;
    tex.channel=transform?.texCoord??info.texCoord??0;
    if(transform){
      tex.offset.fromArray(transform.offset||[0,0]);
      tex.repeat.fromArray(transform.scale||[1,1]);
      tex.rotation=transform.rotation||0;
    }
    textures.set(key,tex);
    bitmap(record.source).then(img=>{tex.image=img;tex.needsUpdate=true;},()=>{});
    return tex;
  }
  function material(index, vertexColors){
    const key=index+':'+vertexColors;
    if(materials.has(key))return materials.get(key);
    const m=gltf.materials?.[index]||{}, p=m.pbrMetallicRoughness||{}, [r,g,b,a]=p.baseColorFactor||[1,1,1,1];
    const coat=m.extensions?.KHR_materials_clearcoat, spec=m.extensions?.KHR_materials_specular;
    const metalMap=texture(p.metallicRoughnessTexture), alpha=m.alphaMode||'OPAQUE';
    const values={
      color:new T.Color().setRGB(r,g,b), map:texture(p.baseColorTexture,true),
      metalness:p.metallicFactor??1, roughness:p.roughnessFactor??1, metalnessMap:metalMap,roughnessMap:metalMap,
      normalMap:texture(m.normalTexture), normalScale:new T.Vector2(m.normalTexture?.scale??1,-(m.normalTexture?.scale??1)),
      aoMap:texture(m.occlusionTexture),aoMapIntensity:m.occlusionTexture?.strength??1,
      emissive:new T.Color().fromArray(m.emissiveFactor||[0,0,0]),emissiveMap:texture(m.emissiveTexture,true),
      emissiveIntensity:m.extensions?.KHR_materials_emissive_strength?.emissiveStrength??1,
      opacity:alpha==='BLEND'?a:1,transparent:alpha==='BLEND',depthWrite:alpha!=='BLEND',
      alphaTest:alpha==='MASK'?(m.alphaCutoff??0.5):0,side:m.doubleSided?T.DoubleSide:T.FrontSide,vertexColors
    };
    Object.keys(values).forEach(k=>{if(values[k]===undefined)delete values[k];});
    const bodyPaint=paint?.has(index)&&alpha==='OPAQUE';
    if(bodyPaint){
      // Keep the original color and avoid mirror-like body panels on
      // models authored with zero roughness.
      values.roughness=Math.max(.30,values.roughness);
      values.metalness=Math.min(.50,values.metalness);
    }
    const result=new T.MeshPhysicalMaterial({...values,
      clearcoat:coat?.clearcoatFactor??0,clearcoatRoughness:Math.max(bodyPaint?.22:0,coat?.clearcoatRoughnessFactor??0),
      specularIntensity:spec?.specularFactor??1,specularColor:new T.Color().fromArray(spec?.specularColorFactor??[1,1,1])
    });
    result.name=m.name||'';
    result.userData.sourceMaterial=index;
    result.userData.bodyPaint=!!bodyPaint;
    materials.set(key,result);
    return result;
  }
  const nodes=gltf.nodes.map((record,index)=>{
    const node=new T.Group();
    node.name=record.name||'';
    node.userData={...record.extras,sourceNode:index};
    if(record.matrix)new T.Matrix4().fromArray(record.matrix).decompose(node.position,node.quaternion,node.scale);
    else{
      if(record.translation)node.position.fromArray(record.translation);
      if(record.rotation)node.quaternion.fromArray(record.rotation);
      if(record.scale)node.scale.fromArray(record.scale);
    }
    for(const primitive of gltf.meshes?.[record.mesh]?.primitives||[]){
      if((primitive.mode??4)!==4)throw new Error('삼각형 메시가 아닌 차량 부품이 있습니다.');
      const geometry=new T.BufferGeometry();
      for(const [attr,id] of Object.entries(primitive.attributes))if(names[attr])geometry.setAttribute(names[attr],attribute(id));
      if(primitive.indices!==undefined)geometry.setIndex(attribute(primitive.indices));
      if(!geometry.attributes.normal)geometry.computeVertexNormals();
      const m=material(primitive.material,!!geometry.attributes.color), mesh=new T.Mesh(geometry,m);
      mesh.castShadow=!m.transparent;mesh.receiveShadow=true;mesh.userData.driveVehicle=true;
      node.add(mesh);
    }
    return node;
  });
  gltf.nodes.forEach((n,i)=>{for(const child of n.children||[])nodes[i].add(nodes[child]);});
  const scene=new T.Group();
  for(const i of gltf.scenes[gltf.scene??0].nodes)scene.add(nodes[i]);
  try { await Promise.all(bitmaps.values()); }
  catch(error) { disposeCar(scene);throw error; }
  return scene;
}

export function disposeCar(scene){
  const geometries=new Set(),materials=new Set(),textures=new Set();
  scene.traverse(node=>{
    if(node.geometry)geometries.add(node.geometry);
    for(const material of Array.isArray(node.material)?node.material:[node.material])if(material){
      materials.add(material);
      for(const value of Object.values(material))if(value?.isTexture)textures.add(value);
    }
  });
  geometries.forEach(g=>g.dispose());textures.forEach(t=>t.dispose());materials.forEach(m=>m.dispose());
}
