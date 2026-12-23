const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const listeners = {};
const shown = [];
const opened = [];
let focused = 0;
const origin = 'https://test.invalid';
const clients = {
    matchAll: async () => [{url:origin+'/chat',focus:async()=>focused++,postMessage:()=>{}}],
    openWindow: async url => opened.push(url)
};
const self = {location:{origin}, addEventListener:(name,fn)=>listeners[name]=fn,
    registration:{showNotification:async (title,options)=>shown.push(options)}};
vm.runInNewContext(fs.readFileSync('static/js/sw.js','utf8'),{URL,clients,self});
async function fire(name,event) {
    let promise;
    listeners[name]({...event,waitUntil:p=>promise=p});
    await promise;
}
(async()=>{
    for (const url of ['/chat','/gallery?id=7','https://other.invalid']) {
        await fire('push',{data:{json:()=>({title:'Test',body:'Test',url})}});
        const notification = shown.at(-1);
        assert.ok(fs.existsSync('.'+notification.icon));
        await fire('notificationclick',{notification:{...notification,close(){}}});
    }
    assert.equal(focused,1);
    assert.deepEqual(opened,[origin+'/gallery?id=7',origin+'/']);
    assert.equal(shown.length,3);
    console.log('Worker display and click tests passed');
})().catch(err=>{console.error(err); process.exitCode=1;});
