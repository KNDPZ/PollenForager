'use strict';
let token=sessionStorage.getItem('bio_session')||'';
let currentArtist=null,artistOffset=0,artistQuery='',photos=[],photoIndex=0,galleryViewerArtist='';
let queueOffset=0,queueLimit=40,completedOffset=0,completedQuery='',completedFetchSequence=0;
const $=id=>document.getElementById(id);
const fmtBytes=n=>Number(n||0)>1e9?(n/1e9).toFixed(2)+' GB':(Number(n||0)/1e6).toFixed(1)+' MB';
async function api(path,opt={}){
  const headers={'Content-Type':'application/json',...opt.headers};
  if(token)headers.Authorization='Bearer '+token;
  const response=await fetch(path,{...opt,headers});
  let data=await response.json().catch(()=>({error:'Invalid server response'}));
  if(response.status===401 && path!=='/api/login' && token){sessionStorage.removeItem('bio_session');token='';showPublic();showLogin();throw Error('Session expired. Sign in again.');}
  if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:(data.error||'Request failed'));
  return data;
}
function showLogin(){showPublic();$('login').classList.remove('hidden');$('loginError').textContent='';$('username').focus();}
function closeLogin(){$('login').classList.add('hidden');$('loginForm').reset();}
function showPublic(){closeLogin();$('app').classList.add('hidden');$('publicSite').classList.remove('hidden');$('openDashboard').classList.toggle('hidden',!token);$('openLogin').classList.toggle('hidden',!!token);routePublic();}
function showApp(){closeLogin();$('publicSite').classList.add('hidden');$('app').classList.remove('hidden');navigate('overview');refresh();}
$('openLogin').onclick=showLogin;
$('closeLogin').onclick=closeLogin;
$('login').addEventListener('click',e=>{if(e.target===$('login'))closeLogin();});
$('openDashboard').onclick=showApp;
$('viewPublic').onclick=showPublic;
$('loginForm').onsubmit=async e=>{e.preventDefault();$('loginError').className='error';$('loginError').textContent='';try{const data=await api('/api/login',{method:'POST',body:JSON.stringify({username:$('username').value.trim(),password:$('password').value})});token=data.token;sessionStorage.setItem('bio_session',token);$('password').value='';showApp();}catch(err){$('loginError').textContent=err.message;}};
$('logout').onclick=async()=>{try{await api('/api/logout',{method:'POST'});}catch{}token='';sessionStorage.removeItem('bio_session');showPublic();};
const subtitles={overview:'Live collection, image storage and provider status',artists:'Search, verify and review artist galleries',completed:'Browse completed artist galleries and search by name',settings:'Host detection, crawling schedule and storage',api:'Read-only API integration credentials'};
function navigate(tab){for(const node of document.querySelectorAll('.panel'))node.classList.toggle('hidden',node.id!==tab);for(const b of document.querySelectorAll('.nav'))b.classList.toggle('active',b.dataset.tab===tab);$('pageTitle').textContent={overview:'Overview',artists:'Artists',completed:'Scraped Artists',settings:'Connections & Settings',api:'API Access'}[tab];$('pageSubtitle').textContent=subtitles[tab];if(tab==='artists')loadArtists();if(tab==='completed')loadCompleted();if(tab==='api')loadConnection();if(tab==='settings')loadAccount();}
for(const btn of document.querySelectorAll('.nav'))btn.onclick=()=>navigate(btn.dataset.tab);
async function refresh(){try{
 const s=await api('/api/admin/status');$('statArtists').textContent=s.artist_count.toLocaleString();$('statImages').textContent=s.images.n.toLocaleString();$('statStorage').textContent=fmtBytes(s.images.bytes);$('statQueued').textContent=String(s.jobs.queued||0);$('waspTarget').textContent=s.detected_origin||'Auto: local Docker host port 8080';$('serviceBadge').textContent=s.detected_origin?'WASP connected · '+(s.detected_version||''):'Waiting for WASP';$('syncError').textContent=s.last_wasp_error||s.collection_error||'';$('syncDetails').textContent='Last WASP scan: '+(Number(s.last_wasp_sync)>0?new Date(Number(s.last_wasp_sync)*1000).toLocaleString():'Not yet scanned')+' · revision: '+(s.catalogue_revision||'none');$('serverUrl').value=s.source_url||'';$('autoCollect').checked=s.auto_collect;$('priorityEnabled').checked=s.priority_enabled;$('maxImages').value=s.max_images;$('lastfmConnectionStatus').textContent='Last.fm HTML scraper enabled · no API key required. Stored information is reused until manually refreshed or deleted.';
 const signals=s.priority?.sources||{};
 $('priorityDetails').textContent='Demand '+(signals.demand||0)+' · Charts '+((signals.chart||0)+(signals.catalog_chart||0))+' · Telemetry '+(signals.telemetry||0)+' · Last checked '+readableTime(s.last_priority_sync);
 $('priorityErrors').textContent=s.last_priority_error||'';
 $('priorityList').replaceChildren();
 for(const entry of s.priority?.queued||[]){const el=document.createElement('div');el.className='job';const name=document.createElement('strong');name.textContent=entry.name;const reason=document.createElement('small');reason.className='muted';reason.textContent=entry.trend_reason+' · '+(entry.job_type==='information'?'Missing metadata':'Gallery and metadata');el.append(name,reason);$('priorityList').append(el);}
 if(!(s.priority?.queued||[]).length)$('priorityList').textContent='No priority collection tasks are queued.';
 await loadQueue();
 if(!$('completed').classList.contains('hidden'))await loadCompleted();
 if(currentArtist&&!$('artistEditor').classList.contains('hidden')&&!$('artists').classList.contains('hidden'))await loadArtistInfo();
 const j=await api('/api/admin/jobs');$('recentJobs').replaceChildren();if(!j.items.length)$('recentJobs').textContent='No jobs yet.';for(const job of j.items.slice(0,12)){const el=document.createElement('div');el.className='job';const left=document.createElement('span');left.textContent=job.name;const right=document.createElement('small');right.textContent=job.status+(job.error?' · '+job.error:'');el.append(left,right);$('recentJobs').append(el);}
}catch(e){$('syncError').textContent=e.message;}}
const readableTime=n=>n?new Date(Number(n)*1000).toLocaleString():'—';
async function loadQueue(){
 const q=await api('/api/admin/queue?'+new URLSearchParams({limit:queueLimit,offset:queueOffset}));
 if(queueOffset>0&&!q.queued.length&&q.total){queueOffset=Math.max(0,queueOffset-queueLimit);return loadQueue();}
 $('queueTotals').textContent=q.total.toLocaleString()+' queued · '+q.manual_count+' manual · '+(q.deferred_count||0)+' deferred';
 $('queuePageLabel').textContent=q.total?`Showing ${queueOffset+1}–${queueOffset+q.queued.length} of ${q.total}`:'Queue is empty';
 $('queuePrev').disabled=queueOffset===0;
 $('queueNext').disabled=queueOffset+q.queued.length>=q.total;
 const discovery=q.discovery||{};
 $('activeScanState').textContent=discovery.state==='running'
  ?'WASP catalogue discovery is currently running · started '+readableTime(discovery.started_at)
  :'WASP catalogue discovery idle';
 $('runningStatus').textContent=q.active?'Collecting':discovery.state==='running'?'WASP scan':'Idle';
 $('activeJob').replaceChildren();
 if(q.active){
  const name=document.createElement('strong');name.textContent=q.active.name;
  const meta=document.createElement('span');meta.className='small muted';meta.textContent=`${q.active.job_type==='information'?'Artist information':'Images & information'} · ${q.active.queue_kind==='manual'?'manual request':q.active.queue_kind==='on_demand'?'WASP request':'automatic collection'} · started ${readableTime(q.active.started_at)}`;
  $('activeJob').append(name,meta);
 }else $('activeJob').textContent=discovery.state==='running'?'Discovering artists from WASP…':'No artist is being collected.';
 const cooldown=Number(q.cooldown_until||0);
 $('providerCooldown').classList.toggle('hidden',cooldown<=Date.now()/1000);
 if(cooldown>Date.now()/1000)$('providerCooldown').textContent='Provider requests paused until '+readableTime(cooldown)+'. Queued jobs are preserved.';
 $('queueList').replaceChildren();
 if(!q.queued.length)$('queueList').textContent='Nothing waiting to be scraped.';
 for(let i=0;i<q.queued.length;i++){
  const job=q.queued[i];const el=document.createElement('div');el.className='queue-row';
  const position=document.createElement('span');position.className='queue-position';position.textContent='#'+(queueOffset+i+1);
  const name=document.createElement('span');name.className='queue-artist';name.textContent=job.name;
  const badge=document.createElement('span');badge.className='queue-pill'+(job.queue_kind==='manual'?' manual':'');badge.textContent=job.queue_kind==='manual'?'Manual':job.queue_kind==='on_demand'?'WASP request':job.trend_priority>0?(job.trend_reason||'WASP priority'):'Automatic';
  const age=document.createElement('small');age.className='muted';age.textContent=job.retry_at>Date.now()/1000?'Retry '+readableTime(job.retry_at):'Queued '+readableTime(job.created_at);
  el.append(position,name,badge,age);$('queueList').append(el);
 }
}
$('refreshPriority').onclick=async()=>{try{await api('/api/admin/priority-refresh',{method:'POST'});$('priorityDetails').textContent='Priority refresh scheduled. The next dashboard refresh will show updated rankings.';}catch(e){$('priorityErrors').textContent=e.message;}};
$('queuePrev').onclick=()=>{queueOffset=Math.max(0,queueOffset-queueLimit);loadQueue().catch(e=>$('syncError').textContent=e.message);};
$('queueNext').onclick=()=>{queueOffset+=queueLimit;loadQueue().catch(e=>$('syncError').textContent=e.message);};
async function loadCompleted(){
 const requestId=++completedFetchSequence;
 try{
  const data=await api('/api/admin/completed?'+new URLSearchParams({query:completedQuery,limit:50,offset:completedOffset}));
  if(requestId!==completedFetchSequence)return;
  if(completedOffset>0&&!data.items.length&&data.total){completedOffset=Math.max(0,completedOffset-50);return loadCompleted();}
  $('completedTotal').textContent=data.total.toLocaleString()+' scraped artist'+(data.total===1?'':'s');
  $('completedPageLabel').textContent=data.total?`Showing ${completedOffset+1}–${completedOffset+data.items.length} of ${data.total}`:'No scraped artists';
  $('completedPrev').disabled=completedOffset===0;
  $('completedNext').disabled=completedOffset+data.items.length>=data.total;
  $('completedList').replaceChildren();
  if(!data.items.length){
   const empty=document.createElement('p');empty.className='scraped-empty muted';
   empty.textContent=completedQuery?'No scraped artists match “'+completedQuery+'”.':'No artists have been scraped yet. Collected artists will appear here automatically.';
   $('completedList').append(empty);return;
  }
  for(const artist of data.items){
   const button=document.createElement('button');button.type='button';button.className='scraped-artist';button.title='Open '+artist.name+' gallery';
   const portrait=document.createElement('span');portrait.className='scraped-portrait';
   const initials=document.createElement('span');initials.className='scraped-initials';initials.textContent=artist.name.trim().slice(0,2).toUpperCase()||'?';portrait.append(initials);
   if(artist.cover_url){
    const img=document.createElement('img');img.src=artist.cover_url;img.alt='';img.loading='lazy';img.decoding='async';
    img.addEventListener('error',()=>img.remove(),{once:true});portrait.append(img);
   }
   const name=document.createElement('strong');name.className='scraped-name';name.textContent=artist.name;
   const count=document.createElement('small');count.className='muted';count.textContent=artist.image_count===1?'1 saved image':artist.image_count+' saved images';
   button.append(portrait,name,count);
   button.onclick=async()=>{navigate('artists');await selectArtist(artist.id);};
   $('completedList').append(button);
  }
 }catch(e){if(requestId===completedFetchSequence){$('completedTotal').textContent='Unable to load scraped artists: '+e.message;$('completedList').replaceChildren();}}
}
let completedTimer=null;
$('completedQuery').addEventListener('input',()=>{clearTimeout(completedTimer);completedTimer=setTimeout(()=>{completedOffset=0;completedQuery=$('completedQuery').value.trim();loadCompleted();},240);});
$('completedPrev').onclick=()=>{completedOffset=Math.max(0,completedOffset-50);loadCompleted();};
$('completedNext').onclick=()=>{completedOffset+=50;loadCompleted();};
$('syncNow').onclick=async()=>{try{await api('/api/admin/sync',{method:'POST'});$('syncDetails').textContent='Scan requested. Results will appear shortly.';}catch(e){$('syncError').textContent=e.message;}};
$('saveSettings').onclick=async()=>{try{await api('/api/admin/config',{method:'PUT',body:JSON.stringify({server_url:$('serverUrl').value.trim(),auto_collect:$('autoCollect').checked,priority_enabled:$('priorityEnabled').checked,max_images:Number($('maxImages').value)})});$('settingsMessage').textContent='Settings saved. Priority refresh scheduled without a full music scan.';setTimeout(refresh,1300);}catch(e){$('settingsMessage').textContent=e.message;}};
async function loadAccount(){try{const account=await api('/api/admin/account');$('currentAdminUsername').textContent=account.username;$('username').value=account.username;}catch(e){$('currentAdminUsername').textContent='Unavailable';}}
function closeSecurity(which){const form=$(which==='username'?'changeUsernameForm':'changePasswordForm');const trigger=$(which==='username'?'toggleUsername':'togglePassword');form.classList.add('hidden');form.reset();trigger.setAttribute('aria-expanded','false');}
function toggleSecurity(which){const form=$(which==='username'?'changeUsernameForm':'changePasswordForm');const trigger=$(which==='username'?'toggleUsername':'togglePassword');const opening=form.classList.contains('hidden');closeSecurity(which==='username'?'password':'username');form.classList.toggle('hidden',!opening);trigger.setAttribute('aria-expanded',String(opening));if(opening)form.querySelector('input').focus();}
$('toggleUsername').onclick=()=>toggleSecurity('username');
$('togglePassword').onclick=()=>toggleSecurity('password');
$('cancelUsername').onclick=()=>closeSecurity('username');
$('cancelPassword').onclick=()=>closeSecurity('password');
$('changeUsernameForm').onsubmit=async e=>{e.preventDefault();const message=$('usernameMessage');message.textContent='';message.className='small error';const username=$('newAdminUsername').value.trim();const button=$('changeUsernameButton');button.disabled=true;try{const result=await api('/api/admin/username',{method:'PUT',body:JSON.stringify({new_username:username,current_password:$('usernameCurrentPassword').value})});token='';sessionStorage.removeItem('bio_session');showPublic();showLogin();$('username').value=result.username;$('loginError').className='notice';$('loginError').textContent='Username updated. Sign in with the new username and existing password.';}catch(err){message.textContent=err.message;}finally{button.disabled=false;}};
$('changePasswordForm').onsubmit=async e=>{
 e.preventDefault();
 const oldPassword=$('currentAdminPassword').value;
 const newPassword=$('newAdminPassword').value;
 const confirmation=$('confirmAdminPassword').value;
 const message=$('passwordMessage');
 const button=$('changePasswordButton');
 message.className='small error';
 message.textContent='';
 if(newPassword.length<12){message.textContent='Use at least 12 characters.';return;}
 if(newPassword!==confirmation){message.textContent='The new passwords do not match.';return;}
 if(newPassword===oldPassword){message.textContent='Choose a different password.';return;}
 button.disabled=true;
 try{
  await api('/api/admin/password',{method:'PUT',body:JSON.stringify({old_password:oldPassword,new_password:newPassword})});
  $('changePasswordForm').reset();
  token='';
  sessionStorage.removeItem('bio_session');
  showPublic();
  showLogin();
  $('loginError').className='notice';
  $('loginError').textContent='Password changed successfully. Sign in using your new password.';
  $('password').focus();
 }catch(err){message.textContent=err.message;}
 finally{button.disabled=false;}
};
async function loadArtists(){try{const resp=await api('/api/v1/artists?'+new URLSearchParams({query:artistQuery,offset:artistOffset,limit:50}));$('artistList').replaceChildren();for(const artist of resp.items){const btn=document.createElement('button');btn.className='artist-row'+(currentArtist?.id===artist.id?' selected':'');const name=document.createElement('span');name.textContent=artist.name;const info=document.createElement('small');info.textContent=artist.wasp_songs+' songs';btn.append(name,info);btn.onclick=()=>selectArtist(artist.id);$('artistList').append(btn);}$('artistPageLabel').textContent=`Showing ${artistOffset+1}–${artistOffset+resp.items.length}`;$('nextArtist').disabled=resp.items.length<50;$('prevArtist').disabled=artistOffset===0;}catch(e){$('artistList').textContent=e.message;}}
let timer=null;$('artistQuery').addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(()=>{artistOffset=0;artistQuery=$('artistQuery').value.trim();loadArtists();},250);});$('nextArtist').onclick=()=>{artistOffset+=50;loadArtists();};$('prevArtist').onclick=()=>{artistOffset=Math.max(0,artistOffset-50);loadArtists();};
async function selectArtist(id){try{currentArtist=await api('/api/v1/artists/'+encodeURIComponent(id));$('artistEditor').classList.remove('hidden');$('editTitle').textContent=currentArtist.name;$('editSub').textContent=currentArtist.wasp_songs+' WASP songs · '+currentArtist.identity_status+' match';$('sourceName').value=currentArtist.source_name;$('sourceUrl').value=currentArtist.lastfm_profiles?.[0]||currentArtist.source_url||'';$('masterName').value=currentArtist.name;$('extraProfiles').value=(currentArtist.lastfm_profiles||[]).slice(1).join('\n');$('waspAliases').value=(currentArtist.wasp_aliases||[]).join('\n');$('masterMessage').textContent='';$('bio').value=currentArtist.bio;$('bioSource').value=currentArtist.bio_source;$('identityMessage').textContent='';$('identitySearchName').value=currentArtist.name;$('identityVariantLabel').value=currentArtist.name;await Promise.all([loadGallery(),loadArtistInfo(),loadIdentities()]);$('artistEditor').scrollIntoView({behavior:'smooth',block:'start'});}catch(e){alert(e.message);}}
async function loadGallery(){const response=await api('/api/v1/artists/'+encodeURIComponent(currentArtist.id)+'/gallery');photos=response.items;galleryViewerArtist=currentArtist.name;$('galleryPreview').replaceChildren();if(!photos.length){$('galleryPreview').textContent='No saved photos for this identity yet. Collection may be queued, blocked or still running.';return;}for(let i=0;i<photos.length;i++){const img=document.createElement('img');img.src=photos[i].url;img.loading='lazy';img.alt='Artist gallery image '+(i+1);const btn=document.createElement('button');btn.className='thumb';btn.append(img);btn.onclick=()=>viewPhoto(i);$('galleryPreview').append(btn);}}
// Persisted information (not a live Last.fm scrape on every page view).
function infoElement(tag, text, className=''){
 const e=document.createElement(tag);if(className)e.className=className;if(text!==undefined)e.textContent=String(text);return e;
}
function infoSource(section){
 const a=infoElement('a','Source','info-source');
 try{const u=new URL(section.source_url);if(u.protocol==='https:'&&['www.last.fm','last.fm','musicbrainz.org','en.wikipedia.org','www.deezer.com'].includes(u.hostname)){a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';a.textContent=u.hostname.includes('last.fm')?'Last.fm source':u.hostname.includes('wikipedia')?'Wikipedia source':u.hostname.includes('musicbrainz')?'MusicBrainz source':'Deezer source';return a;}}catch{}
 return infoElement('span','Source unavailable','muted small');
}
function infoSection(title, section, node){
 const panel=infoElement('section',undefined,'info-bank-section');
 const head=infoElement('div',undefined,'row between wrap');head.append(infoElement('h4',title));
 if(section){const provenance=infoElement('div',undefined,'info-provenance');provenance.append(infoSource(section),infoElement('span','Saved '+readableTime(section.fetched_at),'small muted'));head.append(provenance);}
 panel.append(head,node);return panel;
}
async function loadArtistInfo(){
 if(!currentArtist)return;
 const artistId=currentArtist.id;
 const root=$('infoBankContent');root.replaceChildren(infoElement('p','Loading saved artist information…','small muted'));
 try{
  const r=await api('/api/v1/artists/'+encodeURIComponent(artistId)+'/information?enqueue=true');
  if(!currentArtist||currentArtist.id!==artistId)return;
  root.replaceChildren();
  $('infoBankStatus').textContent=r.complete?'All sections saved':(4-r.missing.length)+'/4 saved';
  $('infoBankMessage').textContent=r.queued?'Missing sections queued for HTML collection. Previously stored records remain available.':r.running?'HTML collection is running. Stored sections will appear automatically.':'Cache stays until deleted manually. Refresh is administrator-controlled.';
  const sourceLabels=r.source_profiles||[];
  if(sourceLabels.length>1){const sourceRow=infoElement('div',undefined,'info-chips');
   sourceLabels.forEach(x=>sourceRow.append(infoElement('span',x.artist_name,'info-chip')));
   root.append(infoSection('Linked Last.fm source profiles',null,sourceRow));}
  const section=r.sections||{};
  const bio=section.biography;
  const bioNode=infoElement('div');
  const manual=String(r.manual_biography||'').trim();
  if(manual)bioNode.append(infoElement('p',manual,'info-bio'),infoElement('p','Administrator-written biography (takes priority in WASP)','small muted'));
  else if(bio){bioNode.append(infoElement('p',bio.data.content||bio.data.summary||'Biography currently empty.','info-bio'));}
  else bioNode.append(infoElement('p','No biography saved yet.','small muted'));
  if(bio){
   const stats=infoElement('div',undefined,'info-stats');
   if(Number(bio.data.listeners)>0)stats.append(infoElement('span',`${Number(bio.data.listeners).toLocaleString()} Last.fm listeners`));
   if(Number(bio.data.playcount)>0)stats.append(infoElement('span',`${Number(bio.data.playcount).toLocaleString()} Last.fm scrobbles`));
   if(bio.data.mbid)stats.append(infoElement('span','MBID: '+bio.data.mbid));
   bioNode.append(stats);
  }
  root.append(infoSection('Biography & identity',bio,bioNode));
  const tracks=section.popular_tracks;
  const tracksNode=infoElement('div');
  if(tracks&&tracks.data.length){const list=infoElement('ol',undefined,'info-track-list');
   for(const track of tracks.data.slice(0,20)){const li=infoElement('li');li.append(infoElement('span',track.name),infoElement('small',Number(track.playcount||0)>0?Number(track.playcount).toLocaleString()+' Last.fm plays':(tracks.source_url.includes('deezer.com')?'Ranked on Deezer':'Ranked on Last.fm'),'muted'));list.append(li);}tracksNode.append(list);
   tracksNode.append(infoElement('p','WASP will match these against playable HIVE songs and keep HIVE play counts visible.','small muted'));
  }else tracksNode.append(infoElement('p',tracks?'No top tracks returned.':'No top-track rankings saved yet.','small muted'));
  root.append(infoSection('Popular tracks — saved provider order',tracks,tracksNode));
  const tags=section.tags;
  const tagsNode=infoElement('div',undefined,'info-chips');
  if(tags&&tags.data.length){for(const tag of tags.data.slice(0,30))tagsNode.append(infoElement('span',tag.name,'info-chip'));}
  else tagsNode.append(infoElement('p',tags?'No tags returned.':'No tags saved yet.','small muted'));
  root.append(infoSection('Artist tags',tags,tagsNode));
  const similar=section.similar_artists;
  const similarNode=infoElement('div',undefined,'info-chips');
  if(similar&&similar.data.length){for(const item of similar.data.slice(0,24))similarNode.append(infoElement('span',item.name,'info-chip'));}
  else similarNode.append(infoElement('p',similar?'No similar artists returned.':'No similar artists saved yet.','small muted'));
  root.append(infoSection('Similar artists',similar,similarNode));
 }catch(e){$('infoBankStatus').textContent='Unavailable';root.replaceChildren(infoElement('p',e.message,'error'));}
}
$('refreshArtistInfo').onclick=async()=>{if(!currentArtist)return;const id=currentArtist.id;try{await api('/api/admin/artists/'+encodeURIComponent(id)+'/information/refresh',{method:'POST'});$('infoBankMessage').textContent='Manual-priority information refresh queued. Saved records remain available during collection.';queueOffset=0;await loadQueue();}catch(e){$('infoBankMessage').textContent=e.message;}};
$('deleteArtistInfo').onclick=async()=>{if(!currentArtist)return;const artist=currentArtist;
 if(!confirm('Delete the saved biography, popular tracks, tags and similar-artist information for '+artist.name+'? Existing photos and your manual biography will NOT be deleted.'))return;
 try{const res=await api('/api/admin/artists/'+encodeURIComponent(artist.id)+'/information',{method:'DELETE'});await loadArtistInfo();$('infoBankMessage').textContent='Deleted '+res.deleted_sections+' saved sections. Gallery images remain unchanged.';}
 catch(e){$('infoBankMessage').textContent=e.message;}
};
$('saveIdentity').onclick=async()=>{if(!currentArtist)return;try{const response=await api('/api/admin/artists/'+currentArtist.id+'/identity',{method:'PUT',body:JSON.stringify({source_name:$('sourceName').value,source_url:$('sourceUrl').value,bio:$('bio').value,bio_source:$('bioSource').value})});$('identityMessage').textContent='Saved. Manual priority collection queued.';await selectArtist(currentArtist.id);}catch(e){$('identityMessage').textContent=e.message;}};
$('saveMaster').onclick=async()=>{
 if(!currentArtist)return;
 const id=currentArtist.id;
 const urls=[$('sourceUrl').value.trim(),...$('extraProfiles').value.split(/\r?\n/).map(x=>x.trim())].filter(Boolean);
 const aliases=$('waspAliases').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
 const status=$('masterMessage');status.textContent='Saving…';
 try{
  const result=await api('/api/admin/artists/'+encodeURIComponent(id)+'/master-profile',{
    method:'PUT',body:JSON.stringify({display_name:$('masterName').value.trim(),lastfm_profiles:urls,wasp_aliases:aliases})
  });
  await selectArtist(id);
  $('masterMessage').textContent='Saved '+result.profile_count+' approved Last.fm source(s). Metadata and images queued. WASP is unchanged.';
  queueOffset=0;await loadQueue();
 }catch(e){status.textContent=e.message;}
};
$('collectArtist').onclick=async()=>{if(!currentArtist)return;try{await api('/api/admin/artists/'+currentArtist.id+'/collect',{method:'POST'});$('identityMessage').textContent='Manual priority added. Images and missing artist information will be collected; newer manual requests go ahead of it.';queueOffset=0;await loadQueue();}catch(e){$('identityMessage').textContent=e.message;}};
function viewPhoto(i){
 if(!photos.length)return;
 photoIndex=(i+photos.length)%photos.length;
 $('viewer').classList.remove('hidden');
 $('viewerTitle').textContent=galleryViewerArtist||'Artist gallery';
 $('viewerImg').src=photos[photoIndex].url;
 $('viewerImg').alt=`${galleryViewerArtist||'Artist'} photo ${photoIndex+1} of ${photos.length}`;
 $('viewerCount').textContent=`${photoIndex+1} / ${photos.length}`;
 const source=photos[photoIndex].source_url;
 try{const url=new URL(source);if(url.protocol==='https:'&&['www.last.fm','last.fm'].includes(url.hostname)){$('viewerSource').href=url.href;$('viewerSource').classList.remove('hidden');}else{$('viewerSource').removeAttribute('href');$('viewerSource').classList.add('hidden');}}catch{$('viewerSource').removeAttribute('href');$('viewerSource').classList.add('hidden');}
 const strip=$('viewerThumbs');strip.replaceChildren();
 for(let index=0;index<photos.length;index++){
  const button=document.createElement('button');button.type='button';button.className='viewer-thumbnail'+(index===photoIndex?' active':'');
  button.setAttribute('aria-label',`View photo ${index+1}`);button.setAttribute('aria-pressed',String(index===photoIndex));
  const image=document.createElement('img');image.src=photos[index].url;image.loading='lazy';image.alt='';button.append(image);
  button.onclick=()=>viewPhoto(index);strip.append(button);
 }
 const active=strip.children[photoIndex];if(active){strip.scrollLeft=Math.max(0,active.offsetLeft-strip.offsetLeft-(strip.clientWidth-active.clientWidth)/2);}
}
function closeViewer(){$('viewer').classList.add('hidden');$('viewerImg').removeAttribute('src');}
$('closeViewer').onclick=closeViewer;
$('previousPhoto').onclick=()=>viewPhoto(photoIndex-1);
$('nextPhoto').onclick=()=>viewPhoto(photoIndex+1);
$('viewer').addEventListener('click',e=>{if(e.target===$('viewer'))closeViewer();});
document.addEventListener('keydown',e=>{if($('viewer').classList.contains('hidden'))return;
 if(e.key==='Escape'){closeViewer();e.preventDefault();}else if(e.key==='ArrowLeft'){viewPhoto(photoIndex-1);e.preventDefault();}else if(e.key==='ArrowRight'){viewPhoto(photoIndex+1);e.preventDefault();}
});
async function loadConnection(){try{const data=await api('/api/admin/connection');$('apiKey').value=data.api_key;$('syncKey').value=data.sync_key||'';await loadWaspSyncedMasters();}catch(e){$('apiKey').value=e.message;$('syncKey').value='';}}
async function loadWaspSyncedMasters(){
 const box=$('waspSyncedMasters');box.replaceChildren();
 try{const data=await api('/api/v1/wasp-master-sync');
   for(const row of data.items||[]){const el=document.createElement('div');el.className='job';
     const title=document.createElement('strong');title.textContent=row.master_name;
     const detail=document.createElement('small');detail.textContent='WASP: '+row.instance_id+' · Credits: '+(row.wasp_aliases||[]).join(' / ');
     el.append(title,detail);box.append(el);}
   if(!(data.items||[]).length)box.textContent='No WASP master mappings synchronized yet.';
 }catch(e){box.textContent='Unable to load: '+e.message;}
}
$('refreshWaspMappings').onclick=loadWaspSyncedMasters;
$('showKey').onclick=()=>$('apiKey').type=$('apiKey').type==='password'?'text':'password';$('copyKey').onclick=()=>navigator.clipboard.writeText($('apiKey').value).catch(()=>{ $('apiKey').select();document.execCommand('copy');});
$('showSyncKey').onclick=()=>$('syncKey').type=$('syncKey').type==='password'?'text':'password';
$('copySyncKey').onclick=()=>navigator.clipboard.writeText($('syncKey').value).catch(()=>{$('syncKey').select();document.execCommand('copy');});
// Public artist profiles, saved galleries and read-only metadata. No API key in the browser.
let publicOffset=0,publicQuery='',publicTag='',publicRequest=0,publicProfileRequest=0,publicSearchTimer=null;
let publicProfile=null;
async function getPublic(path){const response=await fetch(path,{headers:{Accept:'application/json'}});const data=await response.json();if(!response.ok)throw Error(data.detail||'Unable to load the public collection');return data;}
function publicRouteHash(route){
 const next='#'+route;
 if(location.hash===next)routePublic();else location.hash=next;
}
function routePublic(){
 if($('publicSite').classList.contains('hidden'))return;
 let route='artists';let identifier='';
 try{
  if(location.hash.startsWith('#artist/')){route='profile';identifier=decodeURIComponent(location.hash.slice(8));}
  else if(location.hash.startsWith('#tag/')){route='tag';identifier=decodeURIComponent(location.hash.slice(5));}
  else if(location.hash==='#documentation'){route='docs';}
 }catch{route='artists';}
 const target=route==='profile'?'publicProfile':route==='docs'?'publicDocs':'publicArtists';
 for(const panel of $('publicSite').querySelectorAll('.public-section'))panel.classList.toggle('hidden',panel.id!==target);
 for(const button of $('publicSite').querySelectorAll('.public-tab'))button.classList.toggle('selected',button.dataset.publicTab===(route==='docs'?'publicDocs':'publicArtists'));
 if(route==='profile')loadPublicProfile(identifier);
 else if(route==='docs'){publicProfileRequest++;}
 else{
  publicProfileRequest++;
  const previousTag=publicTag;
  publicTag=route==='tag'?identifier.slice(0,120):'';
  if(previousTag!==publicTag){publicOffset=0;publicQuery='';$('publicSearch').value='';}
  loadPublicArtists();
 }
 window.scrollTo({top:0,behavior:'auto'});
}
for(const button of document.querySelectorAll('.public-tab'))button.onclick=()=>publicRouteHash(button.dataset.publicTab==='publicDocs'?'documentation':'artists');
window.addEventListener('hashchange',routePublic);
$('profileBack').onclick=()=>publicRouteHash('artists');
$('clearPublicTag').onclick=()=>publicRouteHash('artists');
async function loadPublicArtists(){
 if($('publicSite').classList.contains('hidden')||$('publicArtists').classList.contains('hidden'))return;
 const sequence=++publicRequest;const root=$('publicArtistGrid');
 $('publicTagFilter').classList.toggle('hidden',!publicTag);
 $('publicTagText').textContent=publicTag?'Artists tagged “'+publicTag+'”':'';
 $('publicGalleryStatus').textContent='Loading saved artists…';
 try{
  const r=await getPublic('/api/public/artists?'+new URLSearchParams({query:publicQuery,tag:publicTag,limit:30,offset:publicOffset}));
  if(sequence!==publicRequest)return;
  if(publicOffset>0&&!r.items.length&&r.total){publicOffset=Math.max(0,publicOffset-30);return loadPublicArtists();}
  if(!publicTag)$('publicArtistCount').textContent=r.total.toLocaleString();
  $('publicGalleryStatus').textContent=publicTag?`${r.total.toLocaleString()} scraped artists with tag “${publicTag}”`:publicQuery?`${r.total.toLocaleString()} artists matching “${publicQuery}”`:`${r.total.toLocaleString()} artists collected`;
  $('publicPageLabel').textContent=r.total?`${publicOffset+1}–${publicOffset+r.items.length} of ${r.total}`:'No saved galleries yet';
  $('publicPrev').disabled=publicOffset===0;$('publicNext').disabled=publicOffset+r.items.length>=r.total;
  root.replaceChildren();
  if(!r.items.length){const blank=document.createElement('div');blank.className='public-empty';blank.textContent=publicTag?'No scraped artists currently have this saved tag.':publicQuery?'No saved artist galleries matched your search.':'No artist galleries have been collected yet.';root.append(blank);return;}
  for(const artist of r.items){
   const card=document.createElement('button');card.className='public-artist-card';card.type='button';card.setAttribute('aria-label','View '+artist.name+' profile');
   const portrait=document.createElement('span');portrait.className='public-artist-image';const fallback=document.createElement('span');fallback.textContent=artist.name.slice(0,2).toUpperCase();fallback.className='public-artist-fallback';portrait.append(fallback);
   if(artist.cover_url){const img=document.createElement('img');img.alt='';img.loading='lazy';img.decoding='async';img.src=artist.cover_url;img.onerror=()=>img.remove();portrait.append(img);}
   const label=document.createElement('strong');label.textContent=artist.name;const count=document.createElement('small');count.textContent=artist.image_count+' saved photo'+(artist.image_count===1?'':'s');card.append(portrait,label,count);card.onclick=()=>publicRouteHash('artist/'+encodeURIComponent(artist.id));root.append(card);
  }
 }catch(e){if(sequence===publicRequest){$('publicGalleryStatus').textContent='Unable to load galleries';root.replaceChildren();const blank=document.createElement('p');blank.className='error';blank.textContent=e.message;root.append(blank);}}
}
function profileEl(tag,content,cls=''){
 const node=document.createElement(tag);if(cls)node.className=cls;if(content!==undefined)node.textContent=String(content);return node;
}
function safeSource(url){
 try{const parsed=new URL(url);return parsed.protocol==='https:'&&['www.last.fm','last.fm'].includes(parsed.hostname)?parsed.href:null;}catch{return null;}
}
function profileSection(title,source){
 const section=profileEl('section',undefined,'profile-info-card');const header=profileEl('div',undefined,'profile-info-title');header.append(profileEl('h2',title));
 if(source){const u=safeSource(source.source_url);if(u){const a=profileEl('a','Last.fm source ↗','profile-source-link');a.href=u;a.target='_blank';a.rel='noopener noreferrer';header.append(a);}}
 section.append(header);
 if(source?.fetched_at)section.append(profileEl('p','Saved '+readableTime(source.fetched_at),'profile-timestamp'));
 return section;
}
function profileEmpty(message){return profileEl('p',message,'muted profile-empty');}
function renderPublicProfile(result){
 publicProfile=result;
 $('profileName').textContent=result.name;
 $('profileCover').src=result.items[0]?.url||'';$('profileCover').alt=result.name+' artist picture';
 $('profileImageCount').textContent=`${result.count} saved photo${result.count===1?'':'s'}`;
 const records=result.information?.sections||{};
 $('profileSectionCount').textContent=`${Object.keys(records).length} / 4 metadata sections saved`;
 $('profileGalleryCount').textContent=`${result.count} images`;
 const gallery=$('profilePhotoGrid');gallery.replaceChildren();
 result.items.forEach((photo,index)=>{
  const button=profileEl('button',undefined,'profile-gallery-photo');button.type='button';button.setAttribute('aria-label',`Open ${result.name} photo ${index+1}`);
  const img=profileEl('img');img.src=photo.url;img.loading='lazy';img.alt='Artist photo '+(index+1);button.append(img);
  button.onclick=()=>openProfileViewer(index);gallery.append(button);
 });
 $('profileOpenGallery').onclick=()=>openProfileViewer(0);
 $('profileCoverButton').onclick=()=>openProfileViewer(0);
 const root=$('profileInformation');root.replaceChildren();
 // Biography, including optional administrator-curated text and saved Last.fm statistics.
 const bio=records.biography;const sectionBio=profileSection('Biography',bio);
 const manual=String(result.information?.manual_biography||'').trim();
 const scraped=String(bio?.data?.content||bio?.data?.summary||'').trim();
 if(manual){sectionBio.append(profileEl('p',manual,'profile-bio-text'));sectionBio.append(profileEl('p','Administrator-curated biography','profile-timestamp'));}
 if(scraped&&scraped!==manual)sectionBio.append(profileEl('p',scraped,'profile-bio-text'));
 if(!scraped&&!manual)sectionBio.append(profileEmpty('Biography has not been collected yet.'));
 if(bio?.data){const stats=profileEl('div',undefined,'profile-stats');
  if(Number(bio.data.listeners)>0)stats.append(profileEl('span',`${Number(bio.data.listeners).toLocaleString()} listeners`));
  if(Number(bio.data.playcount)>0)stats.append(profileEl('span',`${Number(bio.data.playcount).toLocaleString()} Last.fm plays`));
  if(bio.data.mbid)stats.append(profileEl('span','MusicBrainz ID: '+bio.data.mbid));
  sectionBio.append(stats);
 }
 const savedSources=result.information?.source_profiles||[];
 if(savedSources.length>1){
  const summary=profileEl('div',undefined,'profile-chip-list');
  savedSources.forEach(item=>{const u=safeSource(item.profile_url);if(!u)return;
   const link=profileEl('a',item.artist_name+' ↗','profile-chip profile-chip-link');link.href=u;link.target='_blank';link.rel='noopener noreferrer';summary.append(link);});
  sectionBio.append(profileEl('p','Linked Last.fm artist profiles','profile-timestamp'),summary);
  (result.information?.section_profiles?.biography||[]).slice(1).forEach(other=>{
   const content=String(other.data?.content||other.data?.summary||'').trim();if(!content)return;
   const detail=profileEl('details',undefined,'profile-alt-bio');
   detail.append(profileEl('summary','Alternate biography: '+other.artist_name),profileEl('p',content,'profile-bio-text'));
   sectionBio.append(detail);
  });
 }
 root.append(sectionBio);
 const tracks=records.popular_tracks;const tracksSection=profileSection('Popular tracks',tracks);
 if(Array.isArray(tracks?.data)&&tracks.data.length){
  const list=profileEl('ol',undefined,'profile-track-list');
  tracks.data.forEach((track,i)=>{
   const li=profileEl('li');const label=profileEl('span',track.name||'Unknown track');
   const count=Number(track.playcount||0);const meta=profileEl('small',count>0?count.toLocaleString()+' Last.fm plays':'Rank #'+(track.rank||i+1));
   li.append(label,meta);list.append(li);
  });tracksSection.append(list);
 }else tracksSection.append(profileEmpty('No popular tracks saved yet.'));
 root.append(tracksSection);
 const tags=records.tags;const tagsSection=profileSection('Artist tags',tags);
 if(Array.isArray(tags?.data)&&tags.data.length){const row=profileEl('div',undefined,'profile-chip-list');
  for(const tag of tags.data){if(!tag.name)continue;
   const button=profileEl('button',tag.name,'profile-chip profile-chip-link');button.type='button';button.title='Browse scraped artists tagged '+tag.name;
   button.onclick=()=>publicRouteHash('tag/'+encodeURIComponent(tag.name));row.append(button);
  }tagsSection.append(row);
 }else tagsSection.append(profileEmpty('No artist tags saved yet.'));
 root.append(tagsSection);
 const similar=records.similar_artists;const similarSection=profileSection('Similar artists',similar);
 if(result.similar_artists?.length){const row=profileEl('div',undefined,'profile-chip-list');
  for(const item of result.similar_artists){
   if(item.artist_id){const link=profileEl('button',item.name+' ↗','profile-chip profile-chip-link');link.type='button';link.title='View saved profile of '+item.name;link.onclick=()=>publicRouteHash('artist/'+encodeURIComponent(item.artist_id));row.append(link);}
   else{const plain=profileEl('span',item.name,'profile-chip profile-chip-muted');plain.title='Not yet in the PollenForager public archive';row.append(plain);}
  }similarSection.append(row);
 }else similarSection.append(profileEmpty('No similar artists saved yet.'));
 similarSection.append(profileEl('p','Linked artist names open a profile only when PollenForager has already collected that artist.','small muted'));
 root.append(similarSection);
}
function openProfileViewer(i){
 if(!publicProfile?.items?.length)return;
 photos=publicProfile.items;galleryViewerArtist=publicProfile.name;viewPhoto(i);
}
async function loadPublicProfile(id){
 const sequence=++publicProfileRequest;publicProfile=null;
 $('profileContent').classList.add('hidden');$('profileStatus').textContent='Loading saved artist information…';
 try{
  const result=await getPublic('/api/public/artists/'+encodeURIComponent(id));
  if(sequence!==publicProfileRequest||$('publicProfile').classList.contains('hidden'))return;
  renderPublicProfile(result);$('profileContent').classList.remove('hidden');$('profileStatus').textContent='';
 }catch(e){if(sequence===publicProfileRequest){$('profileStatus').textContent='Cannot open this scraped artist: '+e.message;}}
}
$('publicSearch').addEventListener('input',()=>{clearTimeout(publicSearchTimer);publicSearchTimer=setTimeout(()=>{publicQuery=$('publicSearch').value.trim();publicOffset=0;loadPublicArtists();},220);});
$('publicPrev').onclick=()=>{publicOffset=Math.max(0,publicOffset-30);loadPublicArtists();};
$('publicNext').onclick=()=>{publicOffset+=30;loadPublicArtists();};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('login').classList.contains('hidden'))closeLogin();});
showPublic();setInterval(()=>{if(token&&!document.hidden&&!$('app').classList.contains('hidden'))refresh();},15000);


// v0.1.8a: verified artist identities and local, non-destructive catalogue matching.
async function loadIdentities(){
 if(!currentArtist)return;
 const artistId=currentArtist.id;
 const root=$('identityList');root.replaceChildren(infoElement('p','Reading saved identities…','small muted'));
 try{
  const result=await api('/api/v1/artists/'+encodeURIComponent(artistId)+'/identities');
  if(!currentArtist||currentArtist.id!==artistId)return;
  root.replaceChildren();
  if(!result.items.length){root.append(infoElement('p','No verified identity variants yet. Search or enter a provider artist ID to start separating this name.','small muted'));return;}
  for(const identity of result.items){
   const item=infoElement('div',undefined,'identity-item');
   const heading=infoElement('div',undefined,'row between wrap');
   heading.append(infoElement('strong',identity.label+' — '+(identity.disambiguation||'Verified provider identity')));
   const collect=infoElement('button','Collect catalogue','primary');collect.type='button';
   collect.onclick=async()=>{collect.disabled=true;try{await api('/api/admin/identities/'+encodeURIComponent(identity.id)+'/collect',{method:'POST'});$('identityStatus').textContent='Identity catalogue queued with manual priority.';}catch(e){$('identityStatus').textContent=e.message;}finally{collect.disabled=false;}};
   heading.append(collect);item.append(heading);
   item.append(infoElement('p',[identity.musicbrainz_id?'MBID: '+identity.musicbrainz_id:'',identity.deezer_artist_id?'Deezer: '+identity.deezer_artist_id:''].filter(Boolean).join(' · '),'small muted'));
   item.append(infoElement('p',`${identity.recording_count} indexed recordings · ${identity.information_count} saved metadata sections`,'small muted'));
   root.append(item);
  }
 }catch(e){root.replaceChildren(infoElement('p',e.message,'error'));}
}
$('identitySearchButton').onclick=async()=>{
 const root=$('identitySuggestions');root.replaceChildren(infoElement('p','Searching verified catalogues…','small muted'));
 try{
  const r=await api('/api/admin/identity/search?'+new URLSearchParams({name:$('identitySearchName').value}));
  root.replaceChildren();
  for(const candidate of r.items){
   const item=infoElement('div',undefined,'identity-item');
   const label=infoElement('span',candidate.name+' · '+candidate.provider+(candidate.disambiguation?' · '+candidate.disambiguation:''));
   const choose=infoElement('button','Use this ID');choose.type='button';
   choose.onclick=()=>{$('identityVariantLabel').value=candidate.name;$('identityVariantDisambiguation').value=candidate.disambiguation||'';$(candidate.provider==='musicbrainz'?'identityMBID':'identityDeezerId').value=candidate.id;$('identityStatus').textContent='Candidate selected; review before saving.';};
   item.append(label,choose);root.append(item);
  }
  if(!r.items.length)root.append(infoElement('p','No matches from the available providers.','small muted'));
  if(Object.keys(r.errors).length)root.append(infoElement('p','Some providers were unavailable: '+Object.keys(r.errors).join(', '),'small muted'));
 }catch(e){root.replaceChildren(infoElement('p',e.message,'error'));}
};
$('identitySaveButton').onclick=async()=>{
 if(!currentArtist)return;
 const payload={label:$('identityVariantLabel').value.trim(),disambiguation:$('identityVariantDisambiguation').value.trim(),
    musicbrainz_id:$('identityMBID').value.trim(),deezer_artist_id:$('identityDeezerId').value.trim(),lastfm_name:$('identityLastfmName').value.trim()};
 try{
  await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/identities',{method:'POST',body:JSON.stringify(payload)});
  $('identityStatus').textContent='Verified identity saved. Click Collect catalogue to index its recordings.';
  await loadIdentities();
 }catch(e){$('identityStatus').textContent=e.message;}
};
function getTrackMatchPayload(){return {track_key:$('identityTrackKey').value.trim(),artist:currentArtist.name,
  title:$('identityTrackTitle').value.trim(),album:$('identityTrackAlbum').value.trim(),
  isrc:$('identityISRC').value.trim().toUpperCase(),deezer_track_id:$('identityTrackDeezer').value.trim()};}
$('identityTrackLookup').onclick=async()=>{
 const result=$('identityMatchOutput');result.replaceChildren(infoElement('p','Looking up provider recording credits…'));
 try{
  const payload=getTrackMatchPayload();
  const r=await api('/api/admin/identity/lookup-track',{method:'POST',body:JSON.stringify(payload)});
  result.replaceChildren();
  for(const recording of r.recordings){
   const item=infoElement('div',undefined,'identity-item');
   item.append(infoElement('p',`${recording.provider}: ${recording.title} · ISRC ${recording.isrc||'not provided'}`));
   for(const artist of recording.artists){
     const row=infoElement('div',undefined,'row between wrap');
     row.append(infoElement('span',artist.name+' ('+artist.provider_artist_id+')','small muted'));
     const select=infoElement('button','Use artist ID');select.type='button';
     select.onclick=()=>{$('identityVariantLabel').value=artist.name;
       $(recording.provider==='deezer'?'identityDeezerId':'identityMBID').value=artist.provider_artist_id;
       $('identityStatus').textContent='Candidate filled. Verify identity before saving.';};
     row.append(select);item.append(row);
   }
   result.append(item);
  }
  if(!r.recordings.length)result.append(infoElement('p','No credits could be retrieved. Existing local records remain unchanged.'));
  if(Object.keys(r.errors).length)result.append(infoElement('p','Provider errors: '+Object.values(r.errors).join('; '),'small muted'));
 }catch(e){result.replaceChildren(infoElement('p',e.message,'error'));}
};
$('identityTrackMatch').onclick=async()=>{
 if(!currentArtist)return;
 const root=$('identityMatchOutput');
 try{
  const payload=getTrackMatchPayload();
  const r=await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/matches',{method:'POST',body:JSON.stringify(payload)});
  root.replaceChildren(infoElement('p',`${r.status.toUpperCase()} · ${r.confidence}% confidence · ${r.saved?'Saved matching evidence':'Preview only'}`));
  if(r.reason)root.append(infoElement('p',r.reason,'small muted'));
  for(const candidate of r.candidates){
   const item=infoElement('div',undefined,'identity-item');
   item.append(infoElement('p',`${candidate.label} — ${candidate.disambiguation} (${candidate.confidence}%)`));
   item.append(infoElement('p',candidate.reasons.join('; '),'small muted'));
   if(payload.track_key){
    const approve=infoElement('button','Approve this identity');approve.type='button';
    approve.onclick=async()=>{
     if(!confirm(`Approve ${candidate.label} for WASP track ${payload.track_key}? No MP3 files will be modified.`))return;
     try{await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/matches/approve',{
       method:'POST',body:JSON.stringify({track_key:payload.track_key,identity_id:candidate.identity_id})});
       root.prepend(infoElement('p','Approved; the identity mapping is permanently stored in PollenForager. WASP integration is still separate.','small muted'));
     }catch(e){root.prepend(infoElement('p',e.message,'error'));}
    };
    item.append(approve);
   }
   root.append(item);
  }
 }catch(e){root.replaceChildren(infoElement('p',e.message,'error'));}
};

let identityWaspOffset=0;let identityWaspTotal=0;
async function loadIdentityWaspTracks(){
 if(!currentArtist)return;
 const root=$('identityWaspTracksList');root.replaceChildren(infoElement('p','Matching saved WASP track metadata…','small muted'));
 try{
  const r=await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/wasp-tracks?'+new URLSearchParams({offset:identityWaspOffset,limit:20}));
  identityWaspTotal=r.total;root.replaceChildren();
  $('identityWaspTracksPage').textContent=r.total?`Showing ${identityWaspOffset+1}–${identityWaspOffset+r.items.length} of ${r.total}`:'No WASP track snapshot yet';
  $('identityWaspTracksPrev').disabled=identityWaspOffset===0;
  $('identityWaspTracksNext').disabled=identityWaspOffset+r.items.length>=r.total;
  for(const track of r.items){
   const card=infoElement('div',undefined,'identity-item');
   card.append(infoElement('strong',track.title));
   card.append(infoElement('p',(track.album||'Unknown album')+' · '+track.match.status,'small muted'));
   const matches=track.match.candidates||[];
   for(const candidate of matches.slice(0,3)){
    const line=infoElement('div',undefined,'row between wrap');
    line.append(infoElement('span',candidate.label+' — '+candidate.disambiguation+' ('+candidate.confidence+'%)','small'));
    if(track.match.status!=='approved'){
     const action=infoElement('button','Assign');action.type='button';
     action.onclick=async()=>{
      if(!confirm(`Assign ${track.title} to ${candidate.label} (${candidate.disambiguation})? WAV/MP3 files are untouched.`))return;
      try{
       await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/matches',{method:'POST',body:JSON.stringify(track.metadata)});
       await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/matches/approve',{
           method:'POST',body:JSON.stringify({track_key:track.track_key,identity_id:candidate.identity_id})});
       await loadIdentityWaspTracks();
      }catch(e){$('identityStatus').textContent=e.message;}
     };line.append(action);
    }
    card.append(line);
   }
   if(track.match.status==='approved'){
    const remove=infoElement('button','Remove assignment');remove.type='button';
    remove.onclick=async()=>{
     if(!confirm('Remove the saved assignment for '+track.title+'?'))return;
     try{await api('/api/admin/artists/'+encodeURIComponent(currentArtist.id)+'/matches?'+new URLSearchParams({track_key:track.track_key}),{method:'DELETE'});await loadIdentityWaspTracks();}
     catch(e){$('identityStatus').textContent=e.message;}
    };card.append(remove);
   }
   root.append(card);
  }
  if(!r.items.length)root.append(infoElement('p','Nothing to review. Run a fresh WASP scan from Overview.','small muted'));
 }catch(e){root.replaceChildren(infoElement('p',e.message,'error'));}
}
$('identityWaspTracksLoad').onclick=()=>{identityWaspOffset=0;loadIdentityWaspTracks();};
$('identityWaspTracksPrev').onclick=()=>{identityWaspOffset=Math.max(0,identityWaspOffset-20);loadIdentityWaspTracks();};
$('identityWaspTracksNext').onclick=()=>{if(identityWaspOffset+20<identityWaspTotal)identityWaspOffset+=20;loadIdentityWaspTracks();};
