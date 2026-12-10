const test=require('node:test');
const assert=require('node:assert/strict');
const {reviewItemUnresolved,reviewItemStatus}=require('../tools/review_ui/review.js');
const reviewed={status:'reviewed'};
test('a private reviewed decision cannot hide an unreleased map',()=>{
 assert.equal(reviewItemUnresolved({released:false,riverPath:true,blocker:''},'sections',reviewed),true);
});
test('an approved access map still needs its missing river course',()=>{
 assert.equal(reviewItemUnresolved({released:true,riverPath:false,blocker:''},'sections',reviewed),true);
});
test('a distance or access hold remains actionable with an existing path',()=>{
 assert.equal(reviewItemUnresolved({released:true,riverPath:true,blocker:'Distance under review'},'sections',reviewed),true);
});
test('a section with its map and course and no hold can leave the unresolved list',()=>{
 assert.equal(reviewItemUnresolved({released:true,riverPath:true,blocker:''},'sections'),false);
});
test('a reviewed research item remains separate from catalog approval',()=>{
 assert.equal(reviewItemUnresolved({},'research',reviewed),false);
 assert.equal(reviewItemUnresolved({},'research',{status:'needs-research'}),true);
});
test('a new community submission remains in the review list',()=>{
 assert.equal(reviewItemUnresolved({},'submissions'),true);
 assert.equal(reviewItemUnresolved({},'submissions',reviewed),false);
});
test('an approved map with no course says river path pending instead of exact',()=>{
 assert.equal(reviewItemStatus({released:true,riverPath:false,accessMap:'exact'},'sections'),'River path pending');
});
test('private reviewed status retains the actual section blocker in its label',()=>{
 assert.equal(reviewItemStatus({released:false,riverPath:false,blocker:'Carry not established'},'sections',reviewed),'reviewed · Carry not established');
});
