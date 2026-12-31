// Use only on a separate diagnostic replay. Count actual intersections
// of the deforming control triangles, independently of the raster contact
// solver. These counts cannot certify clearance or fully embedded vertices.
import {posedBodySurface} from '../web/textile_kinematic_surface.js';
import {coarseMaterialSurfaces,staticMaterialContactRows,staticSelfIntersections} from '../web/textile_static_contact.js';
import {constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {H} from '../web/room_fabric.js';

export function audit(sim,meshes){
 const surfaces=coarseMaterialSurfaces(meshes);
 // Fresh topology for the audit. Never initialize or alter a production
 // search tree, which would also change the order of subsequent contacts.
 for(const [i,s] of surfaces.entries()){
   s.material=meshes[i].material;s.prev=s.p;
 }
 const body=posedBodySurface(sim,meshes,meshes[0].material);
 const rows=surfaces.map((s,i)=>{
   const m=meshes[i],e=shellEnergy(constraints(m),m.stepSeconds??H);
   return {vertices:s.p.length,faces:s.faces.length,bodyCrossings:staticMaterialContactRows(
     [s],body,m.material.thickness/2).intersections,membraneJ:e.membraneJ,bendingJ:e.bendingJ,kineticJ:e.kineticJ};
 });
 const {proper,boundary,coplanar,pairs}=staticSelfIntersections(surfaces);
 return {rows,posedFaces:body.faces.length,cloth:{proper,boundary,coplanar,pairs}};
}
