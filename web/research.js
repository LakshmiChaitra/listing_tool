'use strict';
const $=id=>document.getElementById(id);
const MIN_DA=20,PAGE_SIZE=50;
const LIVE='Live verified',PREVIOUS='Previously verified';
const RUN_KEY='listingfinder:active-run:v1',MARKS_KEY='listingfinder:marks:v1',COLUMNS_KEY='listingfinder:columns:v1';
let rows=[],paidRows=[],pendingRows=[],rejectedRows=[],checkedPages=[],mentions=[],presence={};
let mode='live',useBrowserHistory=false,searched=false,exportInProgress=false,existingUploadInProgress=false;
let existingSites=new Set(),confirmedListings=new Set(),activeWebsite='',linkChecks=new Map();
let activeSearch=null,submissionTab='',currentRun=null,options=null,marks={};
let scoreMessage='',scoresBusy=false;
let pricingRows=[],antopsFreeLoaded=false,antopsFreeLoading=false;
let sort={key:'Quality Score',down:true},page=0,selected=new Set(),opened=new Set();
const businessLinkExamples={
'uaeclick.com':{type:'DoFollow',url:'https://www.uaeclick.com/storytellers',checked:'2026-12-10'},
'uaebusiness.ae':{type:'No Follow',url:'https://uaebusiness.ae/listing/bnw-real-estate-developments-business-bay',checked:'2026-12-14'},
'dubaicompanieslist.com':{type:'DoFollow',url:'https://dubaicompanieslist.com/business/company/',checked:'2026-12-10'},
'companiesinqatar.com':{type:'DoFollow',url:'https://companiesinqatar.com/businesses/dohaweb-web-design-qatar/',checked:'2026-12-10'},
'qatarloving.com':{type:'DoFollow',url:'https://www.qatarloving.com/business/company/view/doha-team-trading',checked:'2026-12-10'},
};

function make(tag,text='',className=''){
const node=document.createElement(tag);
if(text!==''&&text!=null)node.textContent=text;
if(className)node.className=className;
return node;
}
function saved(key,fallback){try{return JSON.parse(localStorage.getItem(key))??fallback}catch{return fallback}}
function keep(key,value){try{localStorage.setItem(key,JSON.stringify(value));return true}catch{return false}}

// The visitor's own Serper key, and the tokens that let this browser control its runs. Both stay in this browser.
const KEYS_KEY='listingfinder:own-keys:v1';
const KEY_PROVIDERS=[
{id:'serper',name:'Serper',service:'Serper Google Search',header:'X-Serper-Key',note:'Google results.',test:'A test uses 1 credit.',url:'https://serper.dev/api-key'}];
const KEY_STATUS={saved:'Saved',working:'Working',rejected:'Key rejected',empty:'Out of credits'};
let own={keys:{},tokens:{}},rememberKeys=false,sentKeys={};
function readOwn(name){
try{const value=JSON.parse(window[name].getItem(KEYS_KEY));return value&&typeof value==='object'?{keys:value.keys??{},tokens:value.tokens??{}}:null}catch{return null}
}
function dropRetiredKeys(){
/* Earlier versions could also save Brave and OpenAI keys. Delete them, and keep the Serper key and the run tokens. */
for(const name of ['localStorage','sessionStorage']){
const found=readOwn(name);
if(!found||Object.keys(found.keys).every(id=>id==='serper'))continue;
const keys=found.keys.serper?{serper:found.keys.serper}:{};
try{window[name].setItem(KEYS_KEY,JSON.stringify({keys,tokens:found.tokens}))}
catch{try{window[name].removeItem(KEYS_KEY)}catch{}}
}
}
function loadOwn(){
dropRetiredKeys();
const remembered=readOwn('localStorage'),here=readOwn('sessionStorage');
rememberKeys=!!remembered;
own={keys:(remembered??here)?.keys??{},tokens:{...own.tokens,...here?.tokens,...remembered?.tokens}};
}
function storeOwn(){
const [use,clear]=rememberKeys?['localStorage','sessionStorage']:['sessionStorage','localStorage'];
try{window[clear].removeItem(KEYS_KEY)}catch{}
try{window[use].setItem(KEYS_KEY,JSON.stringify(own));return true}catch{return false}
}
function ownKey(id){return own.keys[id]?.key??''}
function ownSearch(){return !!ownKey('serper')}
function keyHeaders(ids=KEY_PROVIDERS.map(item=>item.id)){
const headers={};
for(const item of KEY_PROVIDERS)if(ids.includes(item.id)&&ownKey(item.id))headers[item.header]=ownKey(item.id);
if(Object.keys(headers).length&&!window.isSecureContext)throw Object.assign(Error('This page is not on a secure connection, so your key was not sent. Open the site with https.'),{final:true});
return headers;
}
function tokenHeader(id){return own.tokens[id]?{'X-Run-Token':own.tokens[id]}:{}}
function keepToken(id,token){
own.tokens=Object.fromEntries([...Object.entries(own.tokens).filter(([name])=>name!==id),[id,token]].slice(-20));
storeOwn();
}
function setKeyStatus(id,status){if(own.keys[id]){own.keys[id].status=status;storeOwn()}}
function showKeyCard(item){
const entry=own.keys[item.id],status=$('key-status-'+item.id);
status.textContent=entry?(KEY_STATUS[entry.status]??'Saved')+' · ends in '+entry.key.slice(-4):'Not set';
status.dataset.status=entry?.status??'';
$('key-test-'+item.id).disabled=$('key-remove-'+item.id).disabled=!entry;
}
function showKeys(){
for(const item of KEY_PROVIDERS)showKeyCard(item);
$('remember-keys').checked=rememberKeys;
updateBudget();
}
function buildKeyCards(){
$('key-list').replaceChildren(...KEY_PROVIDERS.map(item=>{
const card=make('div','','key-card'),label=make('label',item.name+' API key'),input=make('input'),row=make('div','','key-row'),actions=make('div','','key-row');
const status=make('p','Not set','key-status'),result=make('p'),get=make('p');
input.type='password';input.id='key-'+item.id;input.autocomplete='off';input.spellcheck=false;input.maxLength=320;label.htmlFor=input.id;
status.id='key-status-'+item.id;result.id='key-result-'+item.id;
status.setAttribute('role','status');result.setAttribute('role','status');
const button=(text,action)=>{const node=make('button',text,action==='save'?'':'secondary');node.type='button';node.id='key-'+action+'-'+item.id;node.setAttribute('aria-label',text+' '+item.name+' key');return node};
const show=button('Show','show'),save=button('Save','save'),test=button('Test','test'),remove=button('Remove','remove');
const hide=()=>{input.type='password';show.textContent='Show';show.setAttribute('aria-label','Show '+item.name+' key')};
show.addEventListener('click',()=>{if(input.type==='text'){hide();return}input.type='text';show.textContent='Hide';show.setAttribute('aria-label','Hide '+item.name+' key')});
save.addEventListener('click',()=>{
const key=input.value.trim();
if(!/^[!-~]{10,300}$/.test(key)){result.textContent='Enter the whole key: 10 to 300 letters, digits or symbols, with no spaces.';return}
own.keys[item.id]={key,status:'saved'};
input.value='';hide();
result.textContent=storeOwn()?'':'Your browser blocked storage, so the key works only until you leave this page.';
showKeys();
});
input.addEventListener('keydown',event=>{if(event.key==='Enter')save.click()});
test.addEventListener('click',()=>testOwnKey(item));
remove.addEventListener('click',()=>{delete own.keys[item.id];storeOwn();result.textContent='The key was removed from this browser.';showKeys()});
row.append(input,show);actions.append(save,test,remove);
get.append(item.test+' ',pricingLink(item.url,'Get a '+item.name+' key'));
card.append(make('h3',item.name),make('p',item.note),status,label,row,actions,result,get);
return card;
}));
}
async function testOwnKey(item){
const key=ownKey(item.id),result=$('key-result-'+item.id);
$('key-test-'+item.id).disabled=true;
result.textContent='Testing the key…';
try{
const reply=await (await fetch('/api-test',{method:'POST',headers:keyHeaders([item.id])})).json();
if(ownKey(item.id)!==key)return;
if(reply.status)setKeyStatus(item.id,reply.status);
result.textContent=(reply.message??reply.error)+(reply.balance==null?'':' Balance: '+reply.balance.toLocaleString()+' credits.');
}catch(error){result.textContent=error.final?error.message:'The test could not be sent. Try again.'}
finally{showKeys()}
}
function openKeys(){openApi();$('keys-heading').focus();$('keys-heading').scrollIntoView()}
function showKeyUsed(limits){
const line=$('key-used'),most=' Uses at most '+limits.requests+' credits.';
if(ownSearch())line.replaceChildren(make('b','Using your Serper key.'),most);
else if(options.provider)line.replaceChildren(make('b','Using the site’s key.'),most);
else{
const link=make('button','Add your own Serper key for full results.','text-button');
link.type='button';link.addEventListener('click',openKeys);
line.replaceChildren(make('b','Free search, no key.'),' Uses 0 search credits. ',link,' Free search often finds little.');
}
}
function creditsUsed(result){
if(result.user_keys==='search')return ' This run used '+result.credits_used+' of your search credits.';
return result.credits_used||options?.provider?' This run used '+result.credits_used+' of the site’s search credits.':'';
}
function learnFromRun(result){
for(const item of KEY_PROVIDERS){
const seen=result.providers?.[item.service]??{},key=ownKey(item.id);
if(!key||sentKeys[item.id]!==key)continue;
if(seen['key rejected'])setKeyStatus(item.id,'rejected');
else if(seen['quota reached'])setKeyStatus(item.id,'empty');
}
showKeys();
}

// Views of the whole page
function highlightView(name){
for(const button of document.querySelectorAll('nav button')){
const type=button.dataset.submissionType;
const current=type?name==='discovery'&&type===submissionTab:button.dataset.view===name&&(name!=='discovery'||!submissionTab);
if(current)button.setAttribute('aria-current','true');else button.removeAttribute('aria-current');
}
}
function showView(name){
for(const id of ['discovery','pricing','antops-free','api'])$(id+'-view').hidden=id!==name;
highlightView(name==='antops-free'?'pricing':name);
}
function openPricing(){showView('pricing');$('pricing-heading').focus()}
function submissionType(){return submissionTab||'Business Listing'}
function openSubmissionType(type=''){
const previous=submissionType();
submissionTab=type;
$('discovery-heading').textContent=type||'Find listings';
showView('discovery');
$('category').closest('.field').hidden=$('category').disabled=submissionType()!=='Business Listing';
updateBudget();
if(submissionType()!==previous&&!activeSearch)clearResults();
}
async function openApi(){
showView('api');
$('api-heading').focus();
$('api-state').textContent='Loading…';
try{
const status=await (await fetch('/api-status')).json();
const serper=status.providers[0];
$('api-state').textContent=status.public||status.require_user_key?(status.configured?'This site has a search key that visitors share, with a small limit for each search. Your own key is used instead when you add one.':'This site has no search key for visitors. Without your own key, it uses free search engines, which often find little.'):serper.configured?'Serper is set and used first for every search.':status.configured?'Another search key is set. Add LISTINGFINDER_SERPER_API_KEY to use Serper’s free credits first.':
'No search key is set, so ListingFinder uses free search engines, which often time out. Create a free key at serper.dev, add LISTINGFINDER_SERPER_API_KEY to the .env file or to Environment on Render, then restart.';
$('api-test').hidden=status.public||status.require_user_key;
$('api-test').disabled=!serper.configured;
$('api-providers').replaceChildren(...(status.public?[]:[serper].map(item=>{
const box=make('div'),list=make('dl','','counts api-grid');
list.id='api-'+item.name.split(' ')[0].toLowerCase();
box.append(make('h2',item.name+(item.configured?'':' (not set)')));
if(!item.configured&&!item.total_requests)return box;
box.append(list);
const rows=[[item.renews?'Requests left this month':'Credits left (this app’s count)',item.left+' of '+item.limit],['Credits used in total',item.total_billed],['Requests sent in total',item.total_requests],
['Estimated cost','$'+item.total_cost.toFixed(2)],['Last successful request',item.last_success?new Date(item.last_success).toLocaleString():'None yet']];
fillCounts(list,rows);
if(item.errors.length){const errors=make('ul');errors.append(...item.errors.map(error=>make('li',new Date(error.at).toLocaleString()+': '+error.status)));box.append(make('h3','Recent errors'),errors)}
return box;
})));
showCounts('api-counts',status.public?[]:[['Saved directories',status.known.directories],['Moz scores',status.moz?'Connected':'Not set (optional)']]);
$('api-limits').textContent='LISTINGFINDER_SERPER_CREDITS sets the most credits this app may use in total. LISTINGFINDER_SERPER_PRICE_PER_1000 adds a cost estimate if you buy credits.';
}catch{$('api-state').textContent='The API status could not be loaded. Open this page again to retry.'}
}
async function testApi(){
$('api-test').disabled=true;
$('api-result').textContent='Sending one search request…';
try{
const result=await (await fetch('/api-test',{method:'POST'})).json();
await openApi();
$('api-result').textContent=result.message??result.error;
}catch{$('api-result').textContent='The test could not be sent. Check that ListingFinder is running.'}
finally{$('api-test').disabled=false}
}
function pricingLink(url,label){
const link=document.createElement('a');
if(/^https?:/i.test(url??''))link.href=url;
link.textContent=label;
link.target='_blank';
link.rel='noopener noreferrer';
return link;
}
async function openAntopsFree(){
showView('antops-free');
$('antops-free-heading').focus();
if(antopsFreeLoaded||antopsFreeLoading)return;
antopsFreeLoading=true;
const status=$('antops-free-status');
status.textContent='Loading verified options…';
try{
const response=await fetch('/antops-free-options');
if(!response.ok)throw Error('The Antops list could not be loaded. Select Antops free options to retry.');
const result=await response.json();
const body=$('antops-free-body');
body.replaceChildren();
for(const option of result.options){
const row=body.insertRow();
row.insertCell().append(pricingLink(option.url,option.name));
row.insertCell().textContent=option.status==='Free + paid'?'Free plan · paid upgrades available':'Free';
row.insertCell().append(option.summary+' ',pricingLink(option.source,'Publisher source'));
}
$('antops-free-table').hidden=false;
status.textContent=result.options.length+' options with a free route · Checked '+result.checked;
antopsFreeLoaded=true;
}catch(error){status.textContent=error.message}
finally{antopsFreeLoading=false}
}
function renderPricing(){
const body=$('pricing-body'),filter=$('pricing-filter').value;
body.replaceChildren();
for(const result of pricingRows.filter(row=>!filter||row.status===filter)){
const tr=body.insertRow();
const input=tr.insertCell();
if(result.url){
const link=pricingLink(result.url,result.input);
link.className='submission-link';
input.append(link);
}else input.textContent=result.input;
tr.insertCell().textContent=result.status;
const proof=tr.insertCell();
if(result.message)proof.textContent=result.message;
for(const item of result.evidence){
const cited=document.createElement('p');
cited.className='pricing-evidence';
cited.append(item.quote+' ',pricingLink(item.source,'Publisher source'));
proof.append(cited);
}
}
if(!body.rows.length&&pricingRows.length){
const cell=body.insertRow().insertCell();
cell.colSpan=3;
cell.textContent='No results match this filter.';
}
$('pricing-table').hidden=!pricingRows.length;
$('pricing-filter-label').hidden=!pricingRows.length;
}
const pricingButtons=['pricing-go','pricing-current','pricing-source-go','pricing-file','pricing-file-go'];
function setPricingBusy(busy){
for(const id of pricingButtons)$(id).disabled=busy;
}
async function pricingRequest(path,payload){
const options=payload instanceof FormData?{body:payload}:
{headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)};
const result=await fetch(path,{method:'POST',...options});
const data=await result.json().catch(()=>({}));
if(!result.ok)throw Error(data.error||'Could not check link pricing.');
return data;
}
async function checkPricingLinks(links,note=''){
const status=$('pricing-status');
pricingRows=[];
$('pricing-filter').value='';
renderPricing();
for(let offset=0;offset<links.length;offset+=8){
status.textContent='Checked '+pricingRows.length+' of '+links.length+' links…';
const data=await pricingRequest('/check-pricing',{links:links.slice(offset,offset+8)});
pricingRows.push(...data.rows);
renderPricing();
}
status.textContent='Checked '+links.length+(links.length===1?' link.':' links.')+(note?' '+note:'');
}
async function startPricing(loadLinks){
const status=$('pricing-status');
setPricingBusy(true);
try{
const {links,note,empty}=await loadLinks();
if(!links.length){status.textContent=empty||note;return}
await checkPricingLinks(links,note);
}catch(error){status.textContent=error.message}
finally{setPricingBusy(false)}
}
$('pricing-form').addEventListener('submit',event=>{
event.preventDefault();
startPricing(()=>({
links:[...new Set($('pricing-links').value.split(/\r?\n/).map(link=>link.trim()).filter(Boolean))],
empty:'Enter at least one link.'
}));
});
$('pricing-current').addEventListener('click',()=>startPricing(()=>({
links:[...new Set([...shown(rows),...paidRows].map(row=>row['Submission URL']))],
empty:'Start research first to load links from your results.'
})));
$('pricing-source-form').addEventListener('submit',event=>{
event.preventDefault();
startPricing(async()=>{
$('pricing-status').textContent='Opening the page and finding its external links…';
const result=await pricingRequest('/pricing-page-links',{url:$('pricing-source-url').value.trim(),section:$('pricing-section').value.trim()});
const note=result.total>result.links.length?'The first '+result.links.length+' of '+result.total+' external links were checked.':
result.links.length?'':($('pricing-section').value.trim()?'No external links were found under that table heading.':'No external links were found in the public page content.');
return {links:result.links,note};
});
});
$('pricing-file-form').addEventListener('submit',event=>{
event.preventDefault();
const file=$('pricing-file').files[0];
if(!file)return;
startPricing(async()=>{
if(!/\.(xlsx|pdf)$/i.test(file.name)||file.size>5000000){
throw Error('Choose an Excel (.xlsx) or PDF file up to 5 MB.');
}
$('pricing-status').textContent='Reading links from the file…';
const upload=new FormData();
upload.append('file',file);
const {links,truncated}=await pricingRequest('/pricing-file-links',upload);
return {links,note:truncated?'Only the first '+links.length+' unique links from the file were checked.':''};
});
});
$('pricing-filter').addEventListener('change',renderPricing);

// Search form
const CUSTOM_LABELS={target:'Target listings',requests:'Search requests',pages:'Websites to check',seconds:'Time limit (minutes)',depth:'Roundup depth',workers:'Websites checked at once'};
async function loadOptions(){
options=await (await fetch('/research-options')).json();
for(const item of options.categories)$('category').add(new Option(item.label,item.id));
for(const [name,item] of Object.entries(options.modes).sort((a,b)=>a[1].target-b[1].target))$('mode').add(new Option(name[0].toUpperCase()+name.slice(1)+': up to '+item.target+' listings',name));
$('mode').add(new Option('Custom','custom'));
$('mode').value='deep';
for(const name of options.industries){
const label=make('label'),input=make('input');
input.type='checkbox';input.value=name;
label.append(input,name);
$('industry-list').append(label);
}
for(const [name,[low,high]] of Object.entries(options.custom)){
const minutes=name==='seconds',start=options.modes.deep[name];
const label=make('label',CUSTOM_LABELS[name],'field'),input=make('input');
input.type='number';input.id='custom-'+name;input.required=true;input.min=minutes?1:low;input.max=minutes?high/60:high;input.value=minutes?start/60:start;
label.append(input);
$('custom-fields').append(label);
}
const label=make('label','Cost limit in US$ (0 for none)','field'),input=make('input');
input.type='number';input.id='custom-cost';input.min=0;input.max=100;input.step='0.01';input.value=0;
label.append(input);
$('custom-fields').append(label);
$('export-view').append(new Option('All listings (complete report)','complete'));
for(const [name,title] of Object.entries(options.views))$('export-view').add(new Option(title,name));
$('export-view').add(new Option('New SEO-qualified listings only','strict'));
updateBudget();
}
function industries(){return [...$('industry-list').querySelectorAll('input:checked')].map(input=>input.value)}
function customLimits(){
const values=Object.fromEntries(Object.keys(options.custom).map(name=>[name,Math.round(Number($('custom-'+name).value)*(name==='seconds'?60:1))]));
return {...values,cost:Number($('custom-cost').value)};
}
function updateBudget(){
if(!options)return;
const custom=$('mode').value==='custom';
$('custom-panel').hidden=!custom;
for(const input of $('custom-fields').querySelectorAll('input'))input.disabled=!custom;
const mine=ownSearch(),most=options.most[mine?'own':'site'],limits=custom?customLimits():(mine?options.own_modes:options.modes)[$('mode').value];
if(custom)for(const name of ['requests','pages','seconds'])limits[name]=Math.min(limits[name],most[name]);
showKeyUsed(limits);
const provider=mine||options.provider;
let cost=mine?0:limits.requests*options.price_per_1000/1000;
if(limits.cost)cost=Math.min(cost,limits.cost);
$('budget').replaceChildren(make('b','At most '+limits.requests+(provider?' search credits':' searches')),' · '+limits.pages+' websites checked · '+Math.round(limits.seconds/60)+' minutes'+
(cost?' · about $'+cost.toFixed(2):mine?' · your provider may charge you':options.provider?' · uses free credits':'')+'. It stops earlier when it finds '+limits.target+'.');
const chosen=industries();
$('industry-selection').textContent=chosen.length?chosen.join(', '):$('url').value.trim()?'Detect from website':'Any industry';
const category=options.categories.find(item=>item.id===$('category').value);
const note=$('category').disabled?'':category?.note;
$('category-note').textContent=note??'';
$('category-note').hidden=!note;
}
async function readWebsite(){
const box=$('suggestion');
if(!$('url').value.trim()){$('url').focus();$('status').textContent='Enter a website address first.';return}
$('read-site').disabled=true;
box.hidden=false;
box.textContent='Reading the website…';
try{
const response=await fetch('/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:$('url').value.trim()})});
const found=await response.json();
if(!response.ok)throw Error(found.error);
const fields={'business-name':found.business_name,'sub-industry':found.sub_industry,products:found.products.join(', '),keywords:found.keywords.join(', '),audience:found.audience};
for(const [id,value] of Object.entries(fields))if(!$(id).value.trim())$(id).value=value;
if(!industries().length)for(const input of $('industry-list').querySelectorAll('input'))input.checked=found.industries.includes(input.value);
$('business-panel').open=true;
box.replaceChildren(make('b','Suggested from the website. Check and correct these before you start.'),
make('small','Read: '+found.sources.map(item=>item.label.toLowerCase()).join(', ')+(found.places.length?' · Address found: '+found.places.join('; '):'')+(found.regions.length?' · Countries mentioned: '+found.regions.join(', '):'')));
if(found.regions.length&&!selectedLocations().length){
const use=make('button','Use '+found.regions[0],'secondary');use.type='button';
use.addEventListener('click',()=>{const input=[...document.querySelectorAll('#locations input[type=checkbox]')].find(item=>item.value===found.regions[0]);if(input){input.checked=true;updateLocationSelection()}use.remove()});
box.append(use);
}
updateBudget();
}catch(error){box.textContent=error.message||'The website could not be read. Enter the details yourself.'}
finally{$('read-site').disabled=false}
}
function searchRequest(){
const chosen=industries(),guest=$('category').value==='guest'&&submissionType()==='Business Listing';
return {url:$('url').value.trim(),industry:chosen[0]??($('url').value.trim()?'Auto':'General Business'),industries:chosen.length?chosen:[$('url').value.trim()?'Auto':'General Business'],
submission_type:guest?'Guest Posting':submissionType(),research_category:submissionType()==='Business Listing'?$('category').value:submissionType()==='Guest Posting'?'guest':'general',
regions:selectedLocations(),pricing:$('pricing-preference').value,business_name:$('business-name').value,sub_industry:$('sub-industry').value,
products:$('products').value,keywords:$('keywords').value,competitors:$('competitors').value,audience:$('audience').value,local_languages:$('local-languages').checked,
exclude:'',existing_sites:[...existingSites],...budgetRequest()};
}
function budgetRequest(){return {mode:$('mode').value,...($('mode').value==='custom'?{custom:customLimits()}:{})}}

// Running research
function setSearching(busy){
$('go').disabled=busy;
$('pause').hidden=$('stop').hidden=!busy||!mayControl();
$('pause').textContent='Pause';
$('find-more').hidden=busy||!currentRun?.can_continue||!mayControl();
}
/* A run on someone's own key can only be changed by the browser that started it. */
function mayControl(){return !currentRun?.user_keys||!!own.tokens[currentRun.id]}
function showCounts(id,items){fillCounts($(id),items)}
function fillCounts(list,items){
list.replaceChildren(...items.map(([label,value,main])=>{const box=make('div','',main?'main':'');box.append(make('dt',label),make('dd',String(value)));return box}));
}
function duration(seconds){const whole=Math.round(seconds);return whole<60?whole+' s':Math.floor(whole/60)+' min '+whole%60+' s'}
function showProgress(event){
$('progress-panel').hidden=false;
$('activity').textContent=event.stage==='complete'?'Research finished':event.activity+(event.activity==='Paused'?'':'…');
$('pause').textContent=event.state==='pause'?'Resume':'Pause';
if(event.state==='pause'&&event.stage!=='paused')$('activity').textContent='Pausing after the current checks…';
$('search-progress').max=event.target;
$('search-progress').value=Math.min(event.verified,event.target);
$('progress-note').textContent=event.verified+' of '+event.target+' toward the target';
showCounts('counts',[['Live verified',event.verified,true],['Previously verified',event.previous],['Need review',event.pending],['Rejected',event.rejected],
['Search results read',event.raw_results],['Unique websites',event.unique_candidates],['Duplicates removed',event.repeats],['Websites checked',event.pages_checked],
['Searches used',event.budget_used],['Searches left',event.budget_left],['Estimated cost','$'+event.cost.toFixed(2)],['Time',duration(event.elapsed)]]);
}
function clearResults(){
rows=[];paidRows=[];pendingRows=[];rejectedRows=[];checkedPages=[];mentions=[];presence={};
currentRun=null;searched=false;scoreMessage='';linkChecks=new Map();selected.clear();opened.clear();page=0;
$('progress-panel').hidden=$('run-result').hidden=true;
$('exportstatus').textContent=$('status').textContent='';
render();
}
function mergeRows(additions){
const merged=new Map(rows.map(row=>[row.Website+'|'+row.listing_key,row]));
for(const row of additions){
if(row['Submission Type']==='Business Listing')for(const [key,old] of merged)if(old.Website===row.Website)merged.delete(key);
merged.set(row.Website+'|'+row.listing_key,row);
}
rows=[...merged.values()];
}
async function* readEvents(response){
if(!response.ok){
const error=await response.json().catch(()=>null);
const problem=Error(error?.error||error?.message||'The research could not start. Check that ListingFinder is running.');
problem.expired=error?.expired;problem.final=response.status===400||response.status===403;
throw problem;
}
const reader=response.body.getReader(),decoder=new TextDecoder();
let buffer='';
try{
while(true){
const {done,value}=await reader.read();
if(done)return;
buffer+=decoder.decode(value,{stream:true});
const lines=buffer.split('\n');
buffer=lines.pop();
for(const line of lines)if(line)yield JSON.parse(line);
}
}finally{reader.cancel().catch(()=>{})}
}
async function follow(open,criteria){
/* Follow one research job. When the connection drops, join it again: the server keeps working. */
const controller=new AbortController();
activeSearch=controller;
setSearching(true);
activeWebsite=criteria.url||criteria.business_name||'';
let attempts=0,request=open;
try{
while(true){
try{
const response=await request(controller.signal),token=response.headers.get('X-Run-Token');
for await(const event of readEvents(response)){
if(token&&event.run_id&&!own.tokens[event.run_id])keepToken(event.run_id,token);
attempts=0;
if(event.stage==='complete'){finishRun(event,criteria);return}
if(event.stage==='failed')throw Object.assign(Error(event.error),{final:true});
if(event.run_id&&currentRun?.id!==event.run_id){
currentRun={id:event.run_id,criteria,can_continue:true};
keep(RUN_KEY,currentRun);
}
if(event.run_id&&currentRun.user_keys!==event.user_keys){currentRun.user_keys=event.user_keys;setSearching(true)}
showProgress(event);
if(event.rows?.length){mergeRows(event.rows);searched=true;render()}
}
throw Error('The connection closed.');
}catch(error){
if(controller.signal.aborted||error.final||error.expired||!currentRun||currentRun.id==null||++attempts>4)throw error;
$('activity').textContent='Reconnecting to the research…';
await new Promise(resolve=>setTimeout(resolve,1000*attempts));
const id=currentRun.id;
request=signal=>fetch('/runs/'+encodeURIComponent(id)+'/stream',{signal,headers:tokenHeader(id)});
}
}
}catch(error){
if(activeSearch!==controller)return;
if(error.expired)keep(RUN_KEY,null);
$('status').textContent=error.message+(rows.length?' The listings found so far are still shown.':'');
$('activity').textContent='Research interrupted';
}finally{
if(activeSearch===controller){activeSearch=null;setSearching(false);render()}
}
}
function finishRun(result,criteria){
rows=result.rows;pendingRows=result.pending_rows??[];rejectedRows=result.rejected_rows??[];
paidRows=result.paid_rows??[];checkedPages=result.checked_pages??[];mentions=result.mentions??[];presence=result.presence??{};
currentRun={id:result.run_id,criteria,can_continue:result.can_continue,user_keys:result.user_keys};
keep(RUN_KEY,currentRun);
searched=true;scoreMessage=result.authority_notice??'';
if(useBrowserHistory){
try{const key=browserHistory.searchKey(criteria);rows=browserHistory.mergeSearch(key,rows);browserHistory.saveSearch(key,rows)}catch{/* Results stay available without browser storage. */}
}
showProgress(result);
learnFromRun(result);
$('run-result').textContent=result.message+creditsUsed(result)+(mayControl()?'':' Only the browser that started this research can continue it. You can still export it, or start new research.');
$('run-result').hidden=false;
$('status').textContent=['Industry: '+result.category,result.notice].filter(Boolean).join(' · ');
if(mode==='live'&&!rows.some(isLive)&&result.research_category==='Public competitor mentions')mode='mentions';
render();
applyKeptScores();
loadRecent();
}
async function start(more=false){
if(activeSearch)return;
if(existingUploadInProgress){$('status').textContent='Wait for the existing-list upload to finish.';return}
if(more&&!currentRun)return;
if($('exclude').value!==[...existingSites].join('\n')&&!await saveExisting())return;
let criteria=currentRun?.criteria,body;
if(more){
body={continue_run:currentRun.id,existing_sites:[...existingSites],...budgetRequest()};
}else{
criteria=searchRequest();
if(!criteria.regions.length){$('status').textContent='Select at least one country, state, city, or Global.';$('locations').open=true;return}
clearResults();
let known=[];
if(useBrowserHistory){
try{known=browserHistory.mergeSearch(browserHistory.searchKey(criteria),[]).slice(0,200).map(row=>({url:row['Submission URL'],region:row['Search region']}))}catch{}
}
body={...criteria,known};
}
$('status').textContent='';
$('run-result').hidden=true;
showProgress({stage:'searching',activity:more?'Looking for more listings':'Analyzing business requirements',target:1,verified:0,previous:0,pending:0,rejected:0,raw_results:0,unique_candidates:0,repeats:0,pages_checked:0,budget_used:0,budget_left:'…',cost:0,elapsed:0});
sentKeys=Object.fromEntries(KEY_PROVIDERS.map(item=>[item.id,ownKey(item.id)]));
await follow(async signal=>fetch('/search?stream=1',{method:'POST',headers:{'Content-Type':'application/json',...keyHeaders(),...(more?tokenHeader(currentRun.id):{})},body:JSON.stringify(body),signal}),criteria);
}
async function control(action){
if(!currentRun)return;
try{
const response=await fetch('/runs/'+encodeURIComponent(currentRun.id)+'/control',{method:'POST',headers:{'Content-Type':'application/json',...tokenHeader(currentRun.id)},body:JSON.stringify({action})});
const result=await response.json();
if(!response.ok)throw Error(result.error);
$('pause').textContent=result.state==='pause'?'Resume':'Pause';
if(action==='stop')$('activity').textContent='Stopping after the current checks…';
}catch(error){$('status').textContent=error.message||'The research could not be changed. Try again.'}
}
function openRun(id,criteria){
if(activeSearch)return;
clearResults();
currentRun={id,criteria,can_continue:false};
sentKeys={};
follow(signal=>fetch('/runs/'+encodeURIComponent(id)+'/stream',{signal,headers:tokenHeader(id)}),criteria);
}
async function loadRecent(){
try{
const {runs}=await (await fetch('/runs')).json();
$('recent-field').hidden=!runs.length;
$('recent-runs').replaceChildren(new Option('Open earlier research',''),...runs.map(run=>new Option(run.title+' · '+run.verified+' verified · '+new Date(run.updated).toLocaleDateString(),run.id)));
}catch{}
}

// Result views
function isExisting(row){return existingSites.has(row.Website?.toLowerCase())}
function isLive(row){return row.Verification===LIVE&&!row.previously_found}
function listingReviewKey(row){return row.listing_key||row['Submission URL']}
function markKey(row){return (activeWebsite||'')+'|'+row.Website}
function mark(row){return marks[markKey(row)]??{}}
function setMark(row,change){marks[markKey(row)]={...mark(row),...change};if(!keep(MARKS_KEY,marks))$('quality-status').textContent='Browser storage is full or blocked, so this change will not be kept.'}
function focused(row){const fit=row['Industry fit']??'';return /^(?:Specialises|Covers)/.test(fit)||/^Mentions/.test(fit)&&row['Directory type']==='Industry directory'}
const VIEWS=[
['live','Live verified','The publisher’s own page was read in this research and shows how to submit a listing.',()=>rows.filter(isLive)],
['previous','Previously verified','Verified in an earlier check but not confirmed today. These do not count toward the target.',()=>rows.filter(row=>!isLive(row))],
['free','Free','Live-verified listings where the publisher states a free option.',()=>rows.filter(row=>isLive(row)&&['Free','Freemium'].includes(row['Pricing status']))],
['paid','Paid','Live-verified listings that need a payment, membership or invitation.',()=>rows.filter(row=>isLive(row)&&['Paid','Membership required','Invitation required'].includes(row['Pricing status']))],
['industry','Industry-specific','Directories that focus on your industry.',()=>rows.filter(row=>isLive(row)&&focused(row))],
['seo','SEO-qualified','DA 20 or more and Spam Score 10% or less, from Moz or an imported file.',()=>rows.filter(row=>isLive(row)&&qualifies(seoQuality(row)))],
['awaiting','Awaiting SEO metrics','Verified listings without DA or Spam Score. You can use and export them now.',()=>rows.filter(row=>isLive(row)&&seoQuality(row)==='Missing scores')],
['competitor','Competitors listed','Directories where a public page names one of your competitors.',()=>[...rows,...pendingRows].filter(row=>row['Competitor presence']?.length)],
['mentions','Competitor mentions','Public pages the search found that name or link to a competitor. This is not a full backlink index.',()=>mentions],
['shortlist','Shortlist','Listings you saved for this website.',()=>[...rows,...pendingRows].filter(row=>mark(row).saved)],
['review','Needs review','Possible opportunities that were blocked, unreadable or unclear. Open each page to decide.',()=>pendingRows],
['rejected','Rejected','Websites that did not qualify, with the reason.',()=>rejectedRows],
['hidden','Hidden','Websites you hid. They are left out of the other views and exports.',()=>[...rows,...pendingRows].filter(row=>mark(row).hidden)]];
const number=value=>value==null||value===''?-1:Number(value);
const COLUMNS=[
['Directory','Directory name',(cell,row)=>{cell.className='name';cell.append(link(row.Homepage||row['Evidence URL'],row['Directory name']||row.Website),make('small',row.Website))}],
['Submission URL','Submission URL',(cell,row)=>{cell.className='long';cell.append(link(row['Submission URL'],row['Submission URL']));if(row['Submission route'])cell.append(make('small',row['Submission route']))}],
['Category','Directory type'],
['Country or place','Locations served',(cell,row)=>{cell.textContent=(row['Locations served']??[row['Search region']]).join(', ')}],
['Industry','Industry fit',(cell,row)=>{cell.textContent=row['Industry fit']??row.Category??''}],
['Price','Pricing status',(cell,row)=>{cell.textContent=row['Pricing status']??'Unknown';if(row['Listing cost'])cell.append(make('small',(row['Pricing status']==='Freemium'?'Upgrades from ':'')+(row.Currency||'')+' '+row['Listing cost']+(row.Billing?' · '+row.Billing:'')))}],
['Quality Score','Quality Score',(cell,row)=>{cell.className='number';cell.append(make('span',row['Quality Score']??'—','score'))}],
['Confidence','Confidence'],
['DA','DA',metric],['PA','PA',metric],['Spam Score','Spam score',metric],
['Verification','Verification',(cell,row)=>{const live=isLive(row);cell.append(make('span',live?LIVE:row.Verification===LIVE?PREVIOUS:row.Verification,live?'live':'warn'));if(!live)cell.append(make('small',row.Reason??row.Status??''))}],
['Last verified','Checked on'],
['Competitors','Competitor presence',(cell,row)=>{if(row['Competitor presence']?.length)cell.append(link(row['Competitor listing URL'],row['Competitor presence'].join(', ')));else cell.textContent='—'}],
['Recommended action','Recommendation']];
const REVIEW=[
['Website','Website',(cell,row)=>{cell.className='name';cell.append(link(row['Submission URL'],row.Website))}],['Status','Verification'],
['Reason','Reason',(cell,row)=>{cell.className='long';cell.textContent=row.Reason??''}],['Price','Pricing status'],['Location','Search region'],
['Evidence','Evidence URL',(cell,row)=>cell.append(link(row['Evidence URL'],'Open page'))]];
const MENTIONS=[['Competitor','Competitor'],['Page','Page title',(cell,row)=>{cell.className='long';cell.append(link(row['Page URL'],row['Page title']||row['Page URL']),make('small',row.Website))}],['Type','Type'],['Links to competitor','Links to competitor'],['Evidence','Evidence',(cell,row)=>{cell.className='long';cell.textContent=row.Evidence}]];
let hiddenColumns=new Set(saved(COLUMNS_KEY,['Category','Industry','Confidence','PA','Last verified','Competitors']));
function link(url,label){return /^https?:/i.test(url??'')?pricingLink(url,label):make('span',label??'')}
function metric(cell,row,key){
cell.className='number';
cell.textContent=row[key]==null?'Unavailable':row[key]+(key==='Spam score'?'%':'');
if(row[key]!=null)cell.title=[row['Metric provider'],row['Metric date'],row['PA scope']==='Homepage'?'Homepage':'',row['PA URL']].filter(Boolean).join(' · ');
}
function shown(list){return list.filter(row=>!isExisting(row)&&!mark(row).hidden)}
function viewRows(name){const list=VIEWS.find(view=>view[0]===name)[3]();return name==='hidden'?list:shown(list)}
function filtered(){
const text=$('find-text').value.trim().toLowerCase(),price=$('price-filter').value,score=Number($('score-filter').value),place=$('place-filter').value,type=$('type-filter').value;
return viewRows(mode).filter(row=>(!text||Object.values(row).flat().join(' ').toLowerCase().includes(text))&&(!price||row['Pricing status']===price)
&&(!score||number(row['Quality Score'])>=score)&&(!place||(row['Locations served']??[row['Search region']]).includes(place))&&(!type||row['Directory type']===type))
.sort((a,b)=>{
const [first,second]=[a[sort.key],b[sort.key]];
const order=['Quality Score','DA','PA','Spam score'].includes(sort.key)?number(first)-number(second):String(first??'').localeCompare(String(second??''));
return (sort.down?-order:order)||number(b['Quality Score'])-number(a['Quality Score']);
});
}
function setChoices(id,values){
const chosen=$(id).value;
$(id).replaceChildren(new Option('Any',''),...[...new Set(values.filter(Boolean))].sort().map(value=>new Option(value,value)));
if([...$(id).options].some(option=>option.value===chosen))$(id).value=chosen;
}
function view(name){mode=name;page=0;selected.clear();render()}
function render(){
for(const [name,title,guide] of VIEWS){
let button=$('view-tabs').querySelector('[data-view="'+name+'"]');
if(!button){
button=make('button');button.type='button';button.dataset.view=name;
button.append(title,make('span'));
button.addEventListener('click',()=>view(name));
$('view-tabs').append(button);
}
const count=viewRows(name).length;
button.lastChild.textContent=count;
button.hidden=!count&&['mentions','competitor','shortlist','hidden'].includes(name)&&mode!==name;
button.setAttribute('aria-pressed',mode===name);
if(mode===name)$('guide').textContent=guide;
}
$('view-tabs').hidden=!searched;
$('guide').hidden=!searched;
$('result-tools').hidden=!searched;
setChoices('place-filter',rows.flatMap(row=>row['Locations served']??[]));
setChoices('type-filter',rows.map(row=>row['Directory type']));
const list=filtered(),pages=Math.max(1,Math.ceil(list.length/PAGE_SIZE));
page=Math.min(page,pages-1);
const visible=list.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE);
$('pager').hidden=pages<2;
$('page-label').textContent='Page '+(page+1)+' of '+pages+' · '+list.length+' results';
$('previous-page').disabled=!page;$('next-page').disabled=page>=pages-1;
$('quality-status').textContent=visible.length?'':!searched?activeSearch?'Listings appear here as they are verified.':'Results appear here after you start research.':
viewRows(mode).length?'No results match these filters.':'Nothing in this view yet.';
$('selection').textContent=selected.size?selected.size+' selected':'None selected';
$('bulk-save').disabled=$('bulk-hide').disabled=!selected.size;
$('bulk-hide').textContent=mode==='hidden'?'Show selected again':'Hide selected';
$('bulk-save').textContent=mode==='shortlist'?'Remove from shortlist':'Shortlist selected';
$('export').disabled=exportInProgress||!!activeSearch;
showScores();
drawTable(visible);
}
function drawTable(visible){
const table=$('table'),simple=mode==='mentions',columns=simple?MENTIONS:['review','rejected'].includes(mode)?REVIEW:COLUMNS.filter(([title])=>!hiddenColumns.has(title));
table.replaceChildren();
table.hidden=!visible.length;
if(table.hidden)return;
const header=table.createTHead().insertRow();
if(!simple){
const cell=make('th'),all=make('input');
cell.scope='col';all.type='checkbox';all.setAttribute('aria-label','Select every result on this page');
all.checked=visible.every(row=>selected.has(row.Website));
all.addEventListener('change',()=>{for(const row of visible)if(all.checked)selected.add(row.Website);else selected.delete(row.Website);render()});
cell.append(all);header.append(cell);
}
for(const [title,key] of columns){
const cell=make('th'),button=make('button',title+(sort.key===key?sort.down?' ↓':' ↑':''));
cell.scope='col';button.type='button';
if(sort.key===key)cell.setAttribute('aria-sort',sort.down?'descending':'ascending');
button.addEventListener('click',()=>{sort={key,down:sort.key===key?!sort.down:['Quality Score','DA','PA'].includes(key)};page=0;render()});
cell.append(button);header.append(cell);
}
if(!simple){const cell=make('th','Actions');cell.scope='col';header.append(cell)}
const body=table.createTBody();
for(const row of visible){
const line=body.insertRow();
if(!simple){
const box=make('input');box.type='checkbox';box.checked=selected.has(row.Website);box.setAttribute('aria-label','Select '+row.Website);
box.addEventListener('change',()=>{if(box.checked)selected.add(row.Website);else selected.delete(row.Website);render()});
line.insertCell().append(box);
}
for(const [,key,draw] of columns){const cell=line.insertCell();if(draw)draw(cell,row,key);else cell.textContent=row[key]??'—'}
if(simple)continue;
const actions=make('div','','row-actions');
const detail=make('button',opened.has(row.Website)?'Close':'Details');detail.type='button';detail.setAttribute('aria-expanded',opened.has(row.Website));detail.setAttribute('aria-label',detail.textContent+' for '+row.Website);
detail.addEventListener('click',()=>{if(opened.has(row.Website))opened.delete(row.Website);else opened.add(row.Website);render()});
const save=make('button',mark(row).saved?'Shortlisted':'Shortlist');save.type='button';save.setAttribute('aria-pressed',!!mark(row).saved);
save.addEventListener('click',()=>{setMark(row,{saved:!mark(row).saved});render()});
actions.append(detail,save);
line.insertCell().append(actions);
if(opened.has(row.Website)){const more=body.insertRow();more.className='detail';const cell=more.insertCell();cell.colSpan=columns.length+2;drawDetails(cell,row)}
}
}
function drawDetails(cell,row){
const grid=make('div','','detail-grid');
function part(title){const box=make('div');box.append(make('h3',title));grid.append(box);return box}
function facts(box,items){const list=make('dl');for(const [name,value] of items){if(!value)continue;const entry=make('dd');entry.append(value instanceof Node?value:String(value));list.append(make('dt',name),entry)}box.append(list)}
const page=(key,label)=>row[key]?link(row[key],label??row[key]):'';
const evidence=part('Evidence'),list=make('ul');
for(const item of row.Evidence?.length?row.Evidence:[row['Free evidence']||row.Reason||row.Status])if(item)list.append(make('li',item));
evidence.append(list,link(row['Evidence URL'],'Open the evidence page'));
facts(part('How to submit'),[['Route',row['Submission route']],['Requirements',row.Requirements],['Instructions',row.Instructions],['Sign-up page',page('Registration URL')],['Contact',row.Contact],['Website link',row['Website link supported']],['Example listing',page('Example listing')]]);
facts(part('Price'),[['Status',row['Pricing status']],['Wording',row['Pricing evidence']],['Limits',row['Free limits']],['Pricing page',page('Pricing URL')],['Source',page('Pricing evidence URL')],['Checked',row['Pricing checked on']]]);
if(row['Quality Score']!=null){
const box=part('Quality Score '+row['Quality Score']+' of 100');
facts(box,Object.entries(row['Score breakdown']??{}).map(([name,value])=>[name,String(value)]));
box.append(make('p',(row['Recommendation reason']??'')+(row['Missing information']?' Not known: '+row['Missing information']+'.':'')));
}
const other=part('Your notes'),note=make('textarea');
note.rows=3;note.value=mark(row).note??'';note.maxLength=1000;note.setAttribute('aria-label','Notes for '+row.Website);
note.addEventListener('change',()=>setMark(row,{note:note.value.trim()}));
other.append(note);
const hide=make('button',mark(row).hidden?'Show in results again':'Hide this website','secondary');hide.type='button';
hide.addEventListener('click',()=>{setMark(row,{hidden:!mark(row).hidden});render()});
other.append(hide);
facts(other,[['Your listing',row['Client listing status']],['Found through',row['Discovery query']],['SEO review',row.DA==null?'':reviewStatus(row)]]);
if(qualifies(seoQuality(row))&&isLive(row)){
const button=make('button',confirmedListings.has(listingReviewKey(row))?'Undo confirmation':'Confirm free & eligible','secondary');button.type='button';
button.addEventListener('click',()=>confirmListing(row));other.append(button);
}
if(isLive(row))renderBacklink(part('Backlink type'),row);
cell.append(grid);
}
function confirmListing(row){
const key=listingReviewKey(row),next=new Set(confirmedListings);
if(next.has(key))next.delete(key);else next.add(key);
try{browserHistory.saveReviews([...next]);confirmedListings=next;render()}catch(error){$('exportstatus').textContent=error.message}
}
function bulk(change){
for(const row of [...rows,...pendingRows])if(selected.has(row.Website))setMark(row,change);
selected.clear();render();
}
async function copySubmissionUrls(){
const list=filtered().filter(row=>!selected.size||selected.has(row.Website)),urls=[...new Set(list.map(row=>row['Submission URL']??row['Page URL']))];
try{await navigator.clipboard.writeText(urls.join('\n'));$('exportstatus').textContent='Copied '+urls.length+(urls.length===1?' URL.':' URLs.')}
catch{$('exportstatus').textContent='The clipboard is not available. Export the list instead.'}
}
function backlinkResult(row){
const key=listingReviewKey(row);
if(linkChecks.has(key))return linkChecks.get(key);
try{return browserHistory.backlink(activeWebsite,key)}catch{return undefined}
}
function backlinkExample(row){
if(row['Submission Type']!=='Business Listing')return undefined;
const example=businessLinkExamples[row.Website?.toLowerCase()];
return example&&Date.now()-Date.parse(example.checked)<90*86400000?example:undefined;
}
function exportLinkType(row){
const checked=backlinkResult(row)?.type;
if(checked)return checked;
const example=backlinkExample(row);
return example?example.type+' (publisher example)':row['Link type']??'Unknown';
}
function renderBacklink(cell,row){
const website=activeWebsite;
const listing=listingReviewKey(row);
const result=backlinkResult(row);
const example=backlinkExample(row);
const value=document.createElement('span');
value.textContent=result?.type??example?.type??row['Link type']??'Unknown';
cell.append(value);
const source=document.createElement('a');
if(example){
source.className='backlink-example';
if(/^https?:/i.test(example.url??''))source.href=example.url;
source.target='_blank';
source.rel='noopener noreferrer';
source.title='Checked on '+example.checked+'. Link settings may vary by listing.';
source.textContent=result?'Publisher example: '+example.type:'Publisher example';
cell.append(source);
}
const check=document.createElement('details');
check.className='backlink-check';
const summary=document.createElement('summary');
summary.textContent='Check backlink';
const form=document.createElement('form');
const label=document.createElement('label');
label.textContent='Published listing URL';
const input=document.createElement('input');
input.type='url';
input.required=true;
input.placeholder='https://…';
input.value=result?.url??'';
label.append(input);
const button=document.createElement('button');
button.type='submit';
button.className='review-button';
button.textContent='Check link';
const status=document.createElement('p');
status.setAttribute('role','status');
status.textContent=result?.message??'Use the public page where your listing is published.';
form.append(label,button,status);
check.append(summary,form);
cell.append(check);
form.addEventListener('submit',async event=>{
event.preventDefault();
button.disabled=true;
status.textContent='Checking the published page…';
const url=input.value.trim();
try{
const response=await fetch('/backlink-type',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({submission_url:row['Submission URL'],published_url:url,website})});
const check=await response.json();
if(!response.ok)throw Error(check.error||'Could not check the backlink.');
const saved={type:check['Link type'],url,message:check.message};
try{browserHistory.saveBacklink(website,listing,saved)}catch{}
if(website===activeWebsite){
linkChecks.set(listing,saved);
if(!cell.isConnected)render();
}
value.textContent=saved.type;
if(example)source.textContent='Publisher example: '+example.type;
status.textContent=saved.message;
}catch(error){
status.textContent=error.message;
}finally{button.disabled=false}
});
}

// DA, PA and Spam Score
const SCORES_KEY='listingfinder:scores:v1',MOST_SCORES=5000;
const SCORE_FIELDS=['DA','PA','Spam score','Metric provider','Metric date','Metric source','PA scope','PA URL','Free confirmed','Eligibility confirmed','Trust review note','Trust evidence URL','Review status'];
/* A public site does not save imported scores, so this browser keeps them for the table and the exports. */
let keptScores=saved(SCORES_KEY,[]);
if(!Array.isArray(keptScores))keptScores=[];
function scoreKey(row){return row.Website+'|'+row.listing_key}
function forScores(list){return list.map(row=>Object.fromEntries(['Submission URL','Website','listing_key','Verification',...SCORE_FIELDS].filter(name=>row[name]!=null).map(name=>[name,row[name]])))}
async function requestScores(path,body){
let response;
try{response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}
catch{throw Error('ListingFinder could not be reached, so no scores were added. Check that it is running.')}
const result=await response.json().catch(()=>({}));
if(!response.ok)throw Error(result.error||'The scores could not be added. Try again.');
const scored=new Map(result.rows.map(row=>[scoreKey(row),row]));
for(const row of rows){
const found=scored.get(scoreKey(row));
if(found)for(const name of SCORE_FIELDS)if(name in found)row[name]=found[name];
}
return result;
}
async function changeScores(waiting,work){
if(scoresBusy)return;
scoresBusy=true;scoreMessage=waiting;render();
try{scoreMessage=await work()}
catch(error){scoreMessage=error.message}
finally{scoresBusy=false;render()}
}
function getMozScores(){
return changeScores('Asking Moz for scores…',async()=>{
const result=await requestScores('/authority',{rows:forScores(shown(rows))});
options.moz=result.moz;
/* Without a token, showScores() says what is needed. */
return result.moz?result.message:'';
});
}
function importScores(){
const file=$('import-file').files[0],checked=$('import-date').value;
if(!file||!checked)return;
return changeScores('Importing scores…',async()=>{
if(file.size>5000000)throw Error('Choose a CSV file up to 5 MB.');
const result=await requestScores('/import',{rows:forScores(rows),csv:await file.text(),checked_on:checked});
let note='';
if(options.public){
const merged=new Map(keptScores.map(item=>[item.scope+'|'+item.url,item]));
for(const item of result.scores){
const key=item.scope+'|'+item.url,earlier=merged.get(key);
if(!earlier||item.checked>=earlier.checked){merged.delete(key);merged.set(key,item)}
}
keptScores=[...merged.values()].slice(-MOST_SCORES);
note=keep(SCORES_KEY,keptScores)?' They are kept in this browser only.':' Browser storage is full or blocked, so they last until you leave this page.';
}
$('import-form').reset();$('import-menu').open=false;
return result.message+note;
});
}
async function applyKeptScores(){
if(!options?.public||!keptScores.length||!rows.length)return;
try{await requestScores('/apply-scores',{rows:forScores(rows),scores:keptScores});render()}
catch(error){scoreMessage=error.message;render()}
}
function showScores(){
const list=shown(rows),scored=list.filter(row=>scoreValue(row.DA)!=null&&scoreValue(row['Spam score'])!=null).length;
const count=scored+' of '+list.length+' listings have scores.';
$('get-moz').hidden=!options||options.public;
$('get-moz').disabled=$('import-go').disabled=scoresBusy||!rows.length;
$('score-status').textContent=[scoreMessage,!list.length?'':(!options?.moz&&scored<list.length?'DA and Spam Score need a Moz token or a CSV import. ':'')+count].filter(Boolean).join(' ');
}

// Exports
let savedFile=null;
function deliver(blob,name){
/* Keep the file until the next export, so it can still be saved when the browser blocks or delays the download. */
if(savedFile)URL.revokeObjectURL(savedFile.href);
savedFile=make('a','Download the file again');
savedFile.href=URL.createObjectURL(blob);savedFile.download=name;savedFile.hidden=true;
document.body.append(savedFile);
savedFile.click();
savedFile.remove();savedFile.hidden=false;
}
async function requestReport(address,body){
let response;
try{response=await fetch(address,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}
catch{throw Error('ListingFinder is not running, so the file could not be made. Start it again with Start.bat (Start.command on a Mac), then press Export.')}
if(!response.ok)throw Error((await response.json().catch(()=>({}))).error||'Could not prepare the report.');
return response;
}
async function reportFile(listings){
const response=await requestReport('/export',{rows:listings});
return {file:await response.blob(),included:Number(response.headers.get('X-Exported-Count')),skipped:Number(response.headers.get('X-Skipped-Count'))};
}
async function strictExport(){
const listings=viewRows('seo').map(row=>({...row,'Link type':exportLinkType(row),...(confirmedListings.has(listingReviewKey(row))?{'Free confirmed':true,'Eligibility confirmed':true}:{})}));
if(!listings.length)throw Error('No listings meet the DA and Spam Score requirements. The other exports do not need SEO scores.');
const report=useBrowserHistory?await browserHistory.prepareDownload(listings,reportFile):await reportFile(listings);
deliver(report.file,'ListingFinder.xlsx');
return 'Exported '+report.included+' new '+(report.included===1?'listing.':'listings.')+(report.skipped?' Skipped '+report.skipped+' already in earlier reports.':'');
}
async function researchExport(name,format){
const all=[...rows,...pendingRows];
const body={view:name,format:name==='complete'?'xlsx':format,selected:[...selected],hidden:all.filter(row=>mark(row).hidden||isExisting(row)).map(row=>row.Website),
notes:Object.fromEntries(all.filter(row=>mark(row).note).map(row=>[row.Website,mark(row).note])),...(options.public&&keptScores.length?{scores:keptScores}:{})};
if(name==='selected'&&!selected.size)throw Error('Select at least one result first.');
const response=await requestReport('/runs/'+encodeURIComponent(currentRun.id)+'/report',body);
const count=Number(response.headers.get('X-Exported-Count'));
deliver(await response.blob(),'ListingFinder-'+name+'.'+body.format);
return 'Exported '+count+(count===1?' listing.':' listings.');
}
async function download(){
if(exportInProgress)return;
if(!currentRun){$('exportstatus').textContent='Open or start a research first.';return}
exportInProgress=true;render();
$('exportstatus').textContent='Preparing the report…';
try{
const name=$('export-view').value;
const message=name==='strict'?await strictExport():await researchExport(name,$('export-format').value);
$('exportstatus').replaceChildren(message+' ',savedFile);
}catch(error){$('exportstatus').textContent=error.message}
finally{exportInProgress=false;render()}
}
function scoreValue(value){
if(value==null||typeof value==='boolean'||!String(value).trim())return null;
const score=Number(String(value).trim().replace(/%$/,''));
return Number.isFinite(score)&&score>=0&&score<=100?score:null;
}
function seoQuality(row){
const [da,spam]=['DA','Spam score'].map(key=>scoreValue(row[key]));
if(da!=null&&da<MIN_DA)return 'Below minimum';
if(spam!=null&&spam>10){
try{
const link=new URL(row['Trust evidence URL']);
if(da!=null&&typeof row['Trust review note']==='string'&&row['Trust review note'].trim()&&['http:','https:'].includes(link.protocol))return 'Trust review';
}catch{}
return 'Avoid';
}
if([da,spam].includes(null))return 'Missing scores';
return spam<5?'Preferred':'Acceptable';
}
function reviewStatus(row){
const tier=seoQuality(row);
if(tier==='Avoid'||tier==='Below minimum')return 'Rejected';
return tier!=='Missing scores'&&row['Metric provider']&&row['Metric date']&&(confirmedListings.has(listingReviewKey(row))||(row['Eligibility confirmed']&&row['Free confirmed']))?'Verified':'Pending';
}
function qualifies(quality){
return ['Preferred','Acceptable','Trust review'].includes(quality);
}

function syncExistingPanel(){
$('exclude').value=[...existingSites].join('\n');
$('existing-count').textContent=existingSites.size?existingSites.size+' saved':'';
}
async function saveExisting(extra='',importedHosts=[]){
const status=$('existing-status');
try{
const text=[$('exclude').value,extra].filter(Boolean).join('\n');
const hosts=[...new Set([...browserHistory.domainInputs(text),...importedHosts])];
let domains=[];
if(hosts.length){
const response=await fetch('/existing-sites',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({hosts})});
const result=await response.json();
if(!response.ok)throw Error(result.error||'Could not save existing sites.');
domains=result.domains;
}
if((text.trim()||importedHosts.length)&&!domains.length)throw Error('No valid website addresses were found.');
browserHistory.saveExistingSites(domains);existingSites=new Set(domains);
syncExistingPanel();
status.textContent=domains.length?domains.length+' existing sites saved and excluded.':'Existing sites list cleared.';
render();
return true;
}catch(error){status.textContent=error.message;return false}
}
async function addExistingFile(event){
const file=event.target.files[0];
if(!file)return;
const status=$('existing-status');
existingUploadInProgress=true;
event.target.disabled=true;
status.textContent='Reading website addresses…';
try{
const before=new Set(existingSites);
let saved;
if(/\.(csv|txt)$/i.test(file.name)){
if(file.size>2000000)throw Error('Choose a CSV or TXT file under 2 MB.');
const entries=await file.text();
if(!browserHistory.domainInputs(entries).length)throw Error('No website addresses found in this file.');
saved=await saveExisting(entries,[...existingSites]);
}else if(/\.(xlsx|pdf)$/i.test(file.name)){
if(file.size>5000000)throw Error('Choose an Excel (.xlsx) or PDF file up to 5 MB.');
const data=new FormData();
data.append('file',file);
const response=await fetch('/existing-site-import',{method:'POST',body:data});
const result=await response.json().catch(()=>({}));
if(!response.ok)throw Error(result.error||'Could not read the upload.');
saved=await saveExisting('',[...new Set([...existingSites,...result.hosts])]);
}else throw Error('Choose an Excel (.xlsx), PDF, CSV or TXT file.');
if(saved){
const added=[...existingSites].filter(site=>!before.has(site)).length;
status.textContent=added
?added+' new '+(added===1?'domain':'domains')+' excluded. Start research to get more links.'
:'These domains were already excluded.';
}
}catch(error){status.textContent=error.message}
finally{
existingUploadInProgress=false;
event.target.disabled=false;
event.target.value='';
}
}

let usCities={};
function selectedLocations(){
const state=$('us-state').value;
const usCity=$('us-city').value;
const uaeCity=$('uae-city').value;
const indiaState=$('india-state').value,indiaCity=$('india-city').value;
const other=$('other-place').value.trim();
const chosen=[...document.querySelectorAll('#locations input[type=checkbox]:checked')].map(input=>{
if(input.value==='USA')return usCity||(state?state+', USA':'USA');
if(input.value==='United Arab Emirates'&&uaeCity)return uaeCity+', United Arab Emirates';
if(input.value==='India'&&(indiaCity||indiaState))return indiaCity||indiaState+', India';
return input.value;
});
return other?[...chosen,other]:chosen;
}
function updateLocationSelection(){
const selected=selectedLocations();
const hasUSA=selected.some(location=>location==='USA'||location.endsWith(', USA'));
const hasUAE=selected.some(location=>location.endsWith('United Arab Emirates'));
const hasIndia=selected.some(location=>location==='India'||location.endsWith(', India'));
for(const [id,visible] of [['india-state',hasIndia],['india-city',hasIndia],['us-state',hasUSA],['us-city',hasUSA],['uae-city',hasUAE]]){
$(id+'-field').hidden=!visible;
$(id).disabled=!visible;
}
$('location-selection').textContent=!selected.length?'Select locations':selected.length<=3?selected.join(' · '):selected.length+' selected';
}
function populateUSCities(){
const state=$('us-state').value;
const select=$('us-city');
select.replaceChildren(new Option('All cities',''));
for(const [area,cities] of Object.entries(usCities).sort(([a],[b])=>a.localeCompare(b))){
if(state&&area!==state)continue;
const group=document.createElement('optgroup');
group.label=area;
for(const city of cities){
const name=state?city:city+', '+area;
group.append(new Option(name,city+', '+area+', USA'));
}
select.append(group);
}
}
let indiaCities={};
function populateIndiaCities(){
const state=$('india-state').value;
$('india-city').replaceChildren(new Option('All cities',''));
for(const [area,cities] of Object.entries(indiaCities)){
if(state&&area!==state)continue;
for(const city of cities)$('india-city').add(new Option(state?city:city+', '+area,city+', '+area+', India'));
}
}
function filterCountries(){
const normalize=text=>text.normalize('NFD').replace(/\p{Diacritic}/gu,'').trim().toLowerCase();
const search=normalize($('country-search').value);
const query=search==='uae'?'united arab emirates':search;
let visible=0;
for(const label of $('country-list').children){
label.hidden=!normalize(label.textContent).includes(query);
if(!label.hidden)visible++;
}
if(!$('country-list').children.length)return;
$('country-status').textContent=visible?'':'No other countries match.';
$('country-status').hidden=visible>0;
}
async function loadCountries(){
try{
const [response,typesResponse,statesResponse,citiesResponse]=await Promise.all([fetch('/locations'),fetch('/submission-types'),fetch('/us-states'),fetch('/cities')]);
if(typesResponse.ok){
for(const type of await typesResponse.json()){
const button=document.createElement('button');
button.type='button';
button.dataset.submissionType=type;
button.textContent=type;
button.addEventListener('click',()=>openSubmissionType(type));
$('submission-nav').append(button);
}
}
if(!response.ok)throw Error('Could not load countries.');
useBrowserHistory=response.headers.get('X-ListingFinder-Browser-History')==='1';
if(!statesResponse.ok||!citiesResponse.ok)throw Error('Could not load states and cities.');
for(const state of await statesResponse.json())$('us-state').add(new Option(state,state));
const cities=await citiesResponse.json();
usCities=cities.USA;
populateUSCities();
indiaCities=cities.India;
for(const state of Object.keys(indiaCities))$('india-state').add(new Option(state,state));
populateIndiaCities();
for(const city of cities.UAE)$('uae-city').add(new Option(city,city));
const countries=await response.json();
const pinned=new Set([...$('pinned-locations').querySelectorAll('input')].map(input=>input.value));
for(const country of countries){
if(pinned.has(country))continue;
const label=document.createElement('label');
const input=document.createElement('input');
input.type='checkbox';
input.value=country;
label.append(input,country);
$('country-list').append(label);
}
updateLocationSelection();
filterCountries();
}catch(error){
$('country-status').textContent='Could not load locations. Reload to try again.';
$('country-status').hidden=false;
}
}

$('nav-discovery').addEventListener('click',()=>openSubmissionType());
$('nav-pricing').addEventListener('click',openPricing);
$('nav-api').addEventListener('click',openApi);
$('antops-back').addEventListener('click',openPricing);
$('open-antops').addEventListener('click',openAntopsFree);
$('save-existing').addEventListener('click',()=>saveExisting());
$('remember-keys').addEventListener('change',event=>{rememberKeys=event.target.checked;storeOwn();showKeys()});
$('research-form').addEventListener('submit',event=>{event.preventDefault();start()});
$('research-form').addEventListener('input',updateBudget);
$('research-form').addEventListener('change',event=>{
if(event.target.id==='category'&&event.target.value==='guest'){event.target.value='general';openSubmissionType('Guest Posting')}
updateBudget();
});
$('read-site').addEventListener('click',readWebsite);
$('pause').addEventListener('click',()=>control($('pause').textContent==='Resume'?'resume':'pause'));
$('stop').addEventListener('click',()=>control('stop'));
$('find-more').addEventListener('click',()=>start(true));
$('export').addEventListener('click',download);
$('get-moz').addEventListener('click',getMozScores);
$('import-form').addEventListener('submit',event=>{event.preventDefault();importScores()});
$('export-view').addEventListener('change',()=>{$('export-format').disabled=['complete','strict'].includes($('export-view').value);if($('export-format').disabled)$('export-format').value='xlsx'});
$('copy-links').addEventListener('click',copySubmissionUrls);
$('bulk-save').addEventListener('click',()=>bulk({saved:mode!=='shortlist'}));
$('bulk-hide').addEventListener('click',()=>bulk({hidden:mode!=='hidden'}));
$('previous-page').addEventListener('click',()=>{page--;render()});
$('next-page').addEventListener('click',()=>{page++;render()});
$('api-test').addEventListener('click',testApi);
$('recent-runs').addEventListener('change',event=>{if(event.target.value)openRun(event.target.value,{url:''})});
for(const id of ['find-text','price-filter','score-filter','place-filter','type-filter'])$(id).addEventListener('input',()=>{page=0;render()});
for(const [title] of COLUMNS){
const label=make('label'),input=make('input');
input.type='checkbox';input.checked=!hiddenColumns.has(title);
input.addEventListener('change',()=>{if(input.checked)hiddenColumns.delete(title);else hiddenColumns.add(title);keep(COLUMNS_KEY,[...hiddenColumns]);render()});
label.append(input,title);
$('column-list').append(label);
}
$('us-state').addEventListener('change',populateUSCities);
$('india-state').addEventListener('change',populateIndiaCities);
$('locations').addEventListener('change',updateLocationSelection);
$('other-place').addEventListener('input',updateLocationSelection);
$('country-search').addEventListener('input',filterCountries);
$('existing-file').addEventListener('change',addExistingFile);
window.addEventListener('storage',event=>{
if(event.storageArea===localStorage&&(event.key===KEYS_KEY||event.key===null)&&(rememberKeys||event.newValue)){loadOwn();showKeys()}
if(event.key===browserHistory.existingSitesKey||event.key===null){try{existingSites=new Set(browserHistory.existingSites());syncExistingPanel();render()}catch{}}
});
marks=saved(MARKS_KEY,{});
loadOwn();
buildKeyCards();
showKeys();
updateLocationSelection();
try{
existingSites=new Set(browserHistory.existingSites());confirmedListings=new Set(browserHistory.reviews());
syncExistingPanel();
}catch(error){$('existing-status').textContent=error.message}
async function begin(){
showView('discovery');
render();
$('go').disabled=true;
try{await Promise.all([loadCountries(),loadOptions()])}
catch{$('status').textContent='The search form could not be loaded. Reload the page to try again.';return}
$('go').disabled=false;
loadRecent();
if(new URLSearchParams(location.search).get('view')==='antops-free'){openAntopsFree();return}
const earlier=saved(RUN_KEY,null);
if(earlier?.id)openRun(earlier.id,earlier.criteria??{url:''});
}
begin();
