const test = require('node:test');
const assert = require('node:assert/strict');
const editor = require('../../web/js/lib/layout-editor.js');
const schema = require('../../web/layout-schema.json');
test('vinyl arm is independently editable and legacy record transforms preserve placement', () => {
 const old={x:100,y:-30,scale:1.5,visible:false};
 const layouts=editor.normalizeLayouts({'vinyl-player':{cover:old}});
 const cover=schema.themes['vinyl-player'].cover,arm=schema.themes['vinyl-player'].arm;
 assert.ok(arm);
 assert.equal(layouts['vinyl-player'].arm.visible,false);
 assert.equal(layouts['vinyl-player'].arm.x,old.x+(cover.x-arm.x)*(1-old.scale));
 assert.equal(layouts['vinyl-player'].arm.y,old.y+(cover.y-arm.y)*(1-old.scale));
 const restored=editor.normalizeLayouts({'vinyl-player':{cover:old,arm:{x:7,visible:true}}});
 assert.equal(restored['vinyl-player'].arm.x,7);assert.equal(restored['vinyl-player'].arm.visible,true);
});
editor.setSchema(schema);
test('legacy projects get independent identity layouts and unknown fields are discarded', () => {
 const a=editor.normalizeLayouts(); const b=editor.normalizeLayouts({ 'flow-player':{cover:{x:80,y:-20,scale:1.3,visible:false},bad:{x:9}}});
 assert.deepEqual(a['flow-player'].cover,{x:0,y:0,scale:1,visible:true,width:560,height:560});
 assert.deepEqual(a['vinyl-player'].cover,{x:0,y:0,scale:1,visible:true});
 assert.equal(b['flow-player'].cover.visible,false); assert.equal(b['vinyl-player'].cover.x,0); assert.equal(b['flow-player'].bad,undefined);
 b['flow-player'].cover.x=500; assert.equal(a['flow-player'].cover.x,0);
});
test('non-finite and out-of-range imported layout values are safe', () => {
 const v=editor.normalizeLayouts({'flow-player':{cover:{x:Infinity,y:NaN,scale:-4,visible:'false'}}});
 assert.deepEqual(v['flow-player'].cover,{x:0,y:0,scale:.25,visible:true,width:560,height:560});
});
test('point transforms and hit testing use the same scaled anchor', () => {
 const project={theme:'flow-player',layouts:editor.normalizeLayouts({'flow-player':{info:{x:200,y:-80,scale:1.5}}})};
 const def=editor.groups(project.theme).info; const point={x:def.x+15,y:def.y+20};
 const mapped=editor.mapPoint(project,'info',point); const back=editor.unmapPoint(project,'info',mapped);
 assert.ok(Math.abs(back.x-point.x)<1e-7 && Math.abs(back.y-point.y)<1e-7);
 assert.equal(editor.hitTest(project,mapped),'info');
 project.layouts['flow-player'].info.visible=false; assert.notEqual(editor.hitTest(project,mapped),'info');
});
test('a hidden group does not draw and group state restores after errors', () => {
 let saves=0, restores=0, calls=0; const ctx={save(){saves++},restore(){restores++},translate(){},scale(){},beginPath(){},rect(){},clip(){}};
 const p={theme:'flow-player',layouts:editor.normalizeLayouts({'flow-player':{cover:{visible:false}}})};
 editor.drawGroup(ctx,p,'cover',()=>{calls++}); assert.equal(calls,0);
 assert.throws(()=>editor.drawGroup(ctx,p,'info',()=>{throw Error('draw error')}));assert.equal(saves,restores);
});

test('flow-player merges progress and controls into one element', () => {
 const flow=editor.groups('flow-player');
 assert.ok(flow.progress); assert.equal(flow.controls,undefined);
 const layouts=editor.normalizeLayouts({'flow-player':{controls:{x:50},progress:{x:10}}});
 assert.equal(layouts['flow-player'].controls,undefined); assert.equal(layouts['flow-player'].progress.x,10);
});
test('width, height, font and per-text sizes are normalized with schema defaults', () => {
 const t=editor.normalizeLayouts({'flow-player':{info:{width:9999,height:'40',font:'SimHei',sizes:{title:30,artist:-5,bogus:3}}}})['flow-player'].info;
 assert.equal(t.width,3840); assert.equal(t.height,40); assert.equal(t.font,'SimHei');
 assert.deepEqual(t.sizes,{title:30,artist:6,album:17});
 const cover=editor.normalizeLayouts({'flow-player':{cover:{font:'X'}}})['flow-player'].cover;
 assert.equal(cover.font,undefined); assert.equal(cover.sizes,undefined);
});
test('box, font and size helpers follow the saved settings', () => {
 const project={theme:'flow-player',layouts:editor.normalizeLayouts({'flow-player':{info:{width:300,height:120,font:'KaiTi',sizes:{title:40}}}})};
 assert.deepEqual(editor.box(project,'info'),{x:90,y:700,width:300,height:120});
 assert.equal(editor.fontOf(project,'info'),'KaiTi'); assert.equal(editor.textSize(project,'info','title'),40);
 assert.equal(editor.textSize(project,'info','artist'),18);
 assert.equal(editor.fontOf(project,'progress'),'Consolas');
 assert.match(editor.cssFont(project,'info','title',700),/^700 40px "KaiTi", /);
 const b=editor.bounds(project,'info'); assert.equal(b.width,300); assert.equal(b.height,120);
});
test('custom detection notices size and text changes but not defaults', () => {
 const plain={theme:'flow-player',layouts:editor.normalizeLayouts()};
 assert.equal(editor.hasCustomLayout(plain),false);
 const sized={theme:'flow-player',layouts:editor.normalizeLayouts({'flow-player':{footer:{sizes:{footer:20}}}})};
 assert.equal(editor.hasCustomLayout(sized),true);
});

test('current lyric options: defaults, bounds and migration of older sizes', () => {
 const fresh=editor.normalizeLayouts()['flow-player'].lyrics;
 assert.deepEqual(fresh.options,{activeScale:118,lineSpacing:100});
 assert.deepEqual(fresh.sizes,{main:33,translation:18});
 const old=editor.normalizeLayouts({'flow-player':{lyrics:{sizes:{main:39,translation:21}}}})['flow-player'].lyrics;
 assert.ok(Math.abs(old.sizes.main-33)<.05 && Math.abs(old.sizes.translation-18)<.05);
 const set=editor.normalizeLayouts({'flow-player':{lyrics:{sizes:{main:40},options:{activeBold:false,activeScale:999,lineSpacing:10}}}})['flow-player'].lyrics;
 assert.equal(set.sizes.main,40); assert.equal(set.options.activeBold,undefined); assert.equal(set.options.activeScale,250); assert.equal(set.options.lineSpacing,50);
 const project={theme:'flow-player',layouts:{'flow-player':{lyrics:set}}};
 assert.equal(editor.optionOf(project,'lyrics','activeScale'),250);
 assert.equal(editor.optionOf({theme:'flow-player',layouts:{}},'lyrics','lineSpacing'),100);
});
