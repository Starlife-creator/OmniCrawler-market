# SPDX-License-Identifier: MIT
"""发现页客户端内联脚本（主题切换、列表搜索/标签胶囊/排序筛选、详情页复制 ID）。"""

from __future__ import annotations

_JS_THEME = """
(function(){
  var key='oc-market-theme',modes=['system','light','dark'];
  var labels={system:'主题：跟随系统',light:'主题：浅色',dark:'主题：深色'};
  var root=document.documentElement,btn=document.getElementById('theme-toggle');
  function read(){try{var v=localStorage.getItem(key);return modes.indexOf(v)>=0?v:'system';}catch(_e){return 'system';}}
  function write(m){try{if(m==='system'){localStorage.removeItem(key);}else{localStorage.setItem(key,m);}}catch(_e){}}
  function sync(m){
    if(m==='light'||m==='dark'){root.setAttribute('data-theme',m);}
    else{root.removeAttribute('data-theme');}
    if(btn){btn.textContent=labels[m]||labels.system;}
  }
  var cur=read();sync(cur);
  if(btn){
    btn.addEventListener('click',function(){
      cur=modes[(modes.indexOf(cur)+1)%modes.length];
      write(cur);sync(cur);
    });
  }
})();
"""

_JS_LIST = """
(function(){
  var q=document.getElementById('q'),kind=document.getElementById('kind'),
      cat=document.getElementById('cat'),sort=document.getElementById('sort'),
      platform=document.getElementById('platform'),
      resetBtn=document.getElementById('reset-filters'),jumpBtn=document.getElementById('jump-result'),
      customTagBtn=document.getElementById('active-custom-tag'),
      live=document.getElementById('live'),nomatch=document.getElementById('nomatch');
  if(!q||!live){return;}
  var cards=[].slice.call(document.querySelectorAll('article.card'));
  var groups=[].slice.call(document.querySelectorAll('section.group[data-kind]'));
  var segTabs=[].slice.call(document.querySelectorAll('[data-kind-tab]'));
  var tagChips=[].slice.call(document.querySelectorAll('[data-tag-chip]'));
  var clearTagBtn=tagChips.find(function(btn){return btn!==customTagBtn&&!btn.getAttribute('data-tag-chip');});
  var cardTags=[].slice.call(document.querySelectorAll('[data-card-tag]'));
  var platformChips=[].slice.call(document.querySelectorAll('[data-card-platform]'));
  // Immutable renderer data: count and filter the same tags without decoding them per keystroke.
  var tagsByCard=new Map(cards.map(function(el){return [el,values(el,'data-tags')];}));
  var total=cards.length;
  var activeTag='',activeTagLabel='',committedQuery='',composing=false;
  function category(){
    var opt=cat.options[cat.selectedIndex];
    return opt?opt.getAttribute('data-category')||'':'';
  }
  function selectCategory(value,scope,keepIntersection){
    var options=[].filter.call(cat.options,function(opt){return value&&opt.getAttribute('data-category')===value;});
    var opt=options.find(function(item){return item.getAttribute('data-scope')===scope;});
    // Keep known category intersections from shared URLs, even if they return zero.
    if(!opt&&(scope==='all'||keepIntersection)){opt=options[0];}
    cat.value=opt?opt.value:'all';
  }
  function changeScope(scope){
    kind.value=scope;
    selectCategory(category(),scope,false);
    apply();
  }
  function syncTabs(k){
    segTabs.forEach(function(tab){
      var on=(tab.getAttribute('data-kind-tab')===k);
      tab.classList.toggle('is-active',on);
      tab.setAttribute('aria-selected',on?'true':'false');
    });
  }
  function syncTagChips(t,counts){
    var hitStatic=false;
    tagChips.forEach(function(chip){
      if(chip===customTagBtn){return;}
      var val=chip.getAttribute('data-tag-chip')||'';
      var on=(val===t);
      if(t&&on){hitStatic=true;}
      if(val){
        var n=counts.get(val)||0;
        chip.querySelector('.tag-chip-num').textContent=String(n);
        chip.setAttribute('aria-label',(chip.getAttribute('data-tag-label')||val)+'，匹配 '+n+' 个条目');
        chip.disabled=!on&&n===0; // An active zero-result tag from a shared URL can still be cleared.
      }
      chip.classList.toggle('is-active',on);
      chip.setAttribute('aria-pressed',on?'true':'false');
    });
    if(customTagBtn){
      if(t&&!hitStatic){
        customTagBtn.setAttribute('data-tag-chip',t);
        customTagBtn.textContent=(activeTagLabel||t)+' ×';
        customTagBtn.hidden=false;
        customTagBtn.classList.add('is-active');
        customTagBtn.setAttribute('aria-pressed','true');
      }else{
        customTagBtn.hidden=true;
        customTagBtn.classList.remove('is-active');
        customTagBtn.setAttribute('aria-pressed','false');
      }
    }
    cardTags.forEach(function(btn){
      var on=Boolean(t&&(btn.getAttribute('data-card-tag')||'')===t);
      btn.classList.toggle('is-active',on);
      btn.setAttribute('aria-pressed',String(on));
    });
  }
  function values(el,attr){
    try{
      var arr=JSON.parse(el.getAttribute(attr)||'[]');
      return Array.isArray(arr)?arr:[];
    }catch(_e){return [];}
  }
  function nums(v){var m=String(v||'').match(/\\d+/g)||[];return m.map(Number);}
  function cmpOrder(a,b){return Number(a.dataset.order)-Number(b.dataset.order);}
  function cmpText(x,y){
    return String(x||'').localeCompare(String(y||''),'zh-CN',{numeric:true,sensitivity:'base'});
  }
  function cmpVersion(a,b){
    var A=nums(a.dataset.version),B=nums(b.dataset.version),i;
    for(i=0;i<Math.max(A.length,B.length);i++){var x=A[i]||0,y=B[i]||0;if(x!==y){return y-x;}}
    return 0;
  }
  function order(list,mode){
    var items=[].slice.call(list.children);
    if((list.dataset.sortMode||'order')===mode){return items;}
    list.dataset.sortMode=mode;
    if(mode==='name'){
      items.sort(function(a,b){return cmpText(a.dataset.name,b.dataset.name)||cmpOrder(a,b);});
    }else if(mode==='category'){
      items.sort(function(a,b){return cmpText(a.dataset.category,b.dataset.category)||cmpText(a.dataset.name,b.dataset.name)||cmpOrder(a,b);});
    }else if(mode==='updated'){
      items.sort(function(a,b){return String(b.dataset.updated||'').localeCompare(String(a.dataset.updated||''))||cmpOrder(a,b);});
    }else if(mode==='version'){
      items.sort(function(a,b){return cmpVersion(a,b)||cmpOrder(a,b);});
    }else{
      items.sort(cmpOrder);
    }
    items.forEach(function(el){list.appendChild(el);});
    return items;
  }
  function syncUrl(query,k,c,t,s,p){
    if(!window.history||!history.replaceState){return;}
    var sp=new URLSearchParams();
    if(query){sp.set('q',query);}
    if(k&&k!=='all'){sp.set('kind',k);}
    if(c){sp.set('cat',c);}
    if(t){sp.set('tag',t);}
    if(p){sp.set('platform',p);}
    if(s&&s!=='order'){sp.set('sort',s);}
    var qs=sp.toString();
    var next=location.pathname+(qs?('?'+qs):'')+location.hash;
    try{history.replaceState(null,'',next);}catch(_e){}
  }
  function apply(writeUrl){
    var needle=committedQuery.toLowerCase(),k=kind.value,c=category(),s=sort.value,shown=0;
    var tagCounts=new Map();
    if(platform){
      platform.disabled=(k!=='all'&&k!=='component');
      if(k!=='component'){platform.value='';}
    }
    var p=platform?platform.value:'';
    platformChips.forEach(function(btn){
      var on=Boolean(p&&btn.getAttribute('data-card-platform')===p);
      btn.classList.toggle('is-active',on);
      btn.setAttribute('aria-pressed',String(on));
    });
    syncTabs(k);
    groups.forEach(function(g){
      var list=g.querySelector('.grid');
      if(!list){return;}
      var items=order(list,s),n=0;
      items.forEach(function(el){
        var ok=true;
        if(needle&&String(el.dataset.search||'').indexOf(needle)<0){ok=false;}
        if(ok&&c&&el.dataset.category!==c){ok=false;}
        if(ok&&k!=='all'&&el.dataset.kind!==k){ok=false;}
        if(ok&&p&&values(el,'data-platforms').indexOf(p)<0){ok=false;}
        if(ok){
          // Selecting a tag replaces the active tag; all other filters still apply.
          var tags=tagsByCard.get(el);
          tags.forEach(function(t){tagCounts.set(t,(tagCounts.get(t)||0)+1);});
          if(activeTag&&tags.indexOf(activeTag)<0){ok=false;}
        }
        el.hidden=!ok;
        if(ok){n++;}
      });
      g.hidden=(n===0);
      var badge=g.querySelector('.count');
      if(badge){badge.textContent=String(n);}
      shown+=n;
    });
    syncTagChips(activeTag,tagCounts);
    var dirty=Boolean(needle||k!=='all'||c||activeTag||s!=='order');
    if(resetBtn){resetBtn.hidden=!dirty;}
    if(writeUrl!==false){syncUrl(committedQuery,k,c,activeTag,s,p);}
    live.textContent='显示 '+shown+' / '+total;
    nomatch.hidden=(shown!==0);
    if(jumpBtn){jumpBtn.hidden=(shown===0);}
  }
  function toggleTag(val,label){
    if(!val||activeTag===val){
      activeTag='';activeTagLabel='';
    }else{
      activeTag=val;activeTagLabel=label||val;
    }
    apply();
  }
  segTabs.forEach(function(tab){
    tab.addEventListener('click',function(){
      var target=tab.getAttribute('data-kind-tab')||'all';
      if(kind.value!==target){changeScope(target);}
    });
  });
  tagChips.forEach(function(chip){
    chip.addEventListener('click',function(){
      var val=chip.getAttribute('data-tag-chip')||'';
      var lbl=chip.getAttribute('data-tag-label')||val;
      var focused=(document.activeElement===chip);
      toggleTag(val,lbl);
      if(focused&&(chip.disabled||chip.hidden)&&clearTagBtn){clearTagBtn.focus();}
    });
  });
  cardTags.forEach(function(btn){
    btn.addEventListener('click',function(){
      var val=btn.getAttribute('data-card-tag')||'';
      toggleTag(val,btn.textContent||val);
    });
  });
  if(platform){
    function selectPlatform(value){
      platform.value=value;
      if(value){kind.value='component';selectCategory(category(),kind.value,true);}
      apply();
    }
    platform.addEventListener('change',function(){selectPlatform(platform.value);});
    platformChips.forEach(function(btn){
      btn.addEventListener('click',function(){
        var value=btn.getAttribute('data-card-platform');
        selectPlatform(value===platform.value?'':value);
      });
    });
  }
  kind.addEventListener('change',function(){changeScope(kind.value);});
  cat.addEventListener('change',function(){
    var opt=cat.options[cat.selectedIndex],scope=opt&&opt.getAttribute('data-scope');
    if(scope){kind.value=scope;}
    apply();
  });
  // IME preedit belongs to the editor, not to the results, live region or share URL.
  function commitQuery(){
    var value=q.value.trim();
    if(value!==committedQuery){committedQuery=value;apply();}
  }
  q.addEventListener('compositionstart',function(){composing=true;});
  q.addEventListener('compositionend',function(){composing=false;commitQuery();});
  ['input','change'].forEach(function(type){
    q.addEventListener(type,function(ev){if(!composing&&!ev.isComposing){commitQuery();}});
    sort.addEventListener(type,apply);
  });
  if(jumpBtn){
    jumpBtn.addEventListener('click',function(){
      // The current DOM order includes both sorting and filters; the original cards array does not.
      var link=document.querySelector('section.group:not([hidden]) article.card:not([hidden]) h3 a');
      if(link){
        link.focus({preventScroll:true});
        link.scrollIntoView({block:'center',inline:'nearest'});
      }
    });
  }
  if(resetBtn){
    resetBtn.addEventListener('click',function(){
      q.value='';committedQuery='';kind.value='all';cat.value='all';activeTag='';activeTagLabel='';sort.value='order';
      apply();q.focus();
    });
  }
  document.addEventListener('keydown',function(ev){
    if(ev.defaultPrevented){return;}
    if(composing||ev.isComposing||ev.keyCode===229){
      // Chromium's native search-box Escape also clears the entire committed prefix.
      if(ev.key==='Escape'&&document.activeElement===q){ev.preventDefault();}
      return;
    }
    if(ev.key==='/'&&!ev.ctrlKey&&!ev.metaKey&&!ev.altKey){
      var active=document.activeElement;
      var tag=active&&active.tagName?active.tagName.toUpperCase():'';
      if(tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT'||(active&&active.isContentEditable)){return;}
      ev.preventDefault();q.focus();if(q.select){q.select();}
    }else if(ev.key==='Escape'&&document.activeElement===q&&q.value){
      q.value='';commitQuery();
    }
  });
  function readUrl(writeUrl){
    var params=new URLSearchParams(location.search);
    q.value=params.get('q')||'';committedQuery=q.value.trim();composing=false;
    ['kind','sort','platform'].forEach(function(key){
      var el=document.getElementById(key);
      if(!el){return;}
      var value=params.get(key);
      el.selectedIndex=0;
      if(value&&[].some.call(el.options,function(opt){return opt.value===value;})){el.value=value;}
    });
    if(platform&&platform.value&&kind.value==='all'){kind.value='component';}
    selectCategory(params.get('cat'),kind.value,true);
    activeTagLabel=(params.get('tag')||'').trim();
    activeTag=activeTagLabel.toLowerCase();
    apply(writeUrl);
  }
  readUrl(true);
  // Following the skip link makes a same-document history entry. Back/Forward do not reload
  // the script; restore every filter (including absent ones) without rewriting the visited URL.
  window.addEventListener('popstate',function(){readUrl(false);});
})();
"""

_JS_DETAIL = r"""
(function(){
  var box=document.getElementById('core-check');
  if(!box){return;}
  var input=document.getElementById('core-version'),out=document.getElementById('core-check-result');
  var bounds=JSON.parse(box.dataset.bounds),remember=document.getElementById('core-remember');
  var note=document.getElementById('core-memory-status'),storage=null,key='';
  var unavailable='此浏览器暂不能为本标签页记住版本，仍可手动核对。';
  function release(raw){
    if(!raw||raw.length>128){return '';}
    var v=raw.trim().replace(/^v/i,'');
    return /^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$/.test(v)?v:'';
  }
  function compare(a,b){
    var lhs=a.split('.'),rhs=b.split('.');
    for(var i=0;i<3;i++){
      if(lhs[i].length!==rhs[i].length){return lhs[i].length-rhs[i].length;}
      if(lhs[i]!==rhs[i]){return lhs[i]<rhs[i]?-1:1;}
    }
    return 0;
  }
  function refresh(){
    var v=release(input.value);
    remember.disabled=!storage||!v;
    if(!input.value.trim()){out.textContent='';return;}
    if(!v){
      out.textContent='无法判断：请填写三段式正式版本号；预发布版请在客户端核对。';return;
    }
    var lower=bounds[0]===null?1:compare(v,bounds[0]);
    var upper=bounds[2]===null?-1:compare(v,bounds[2]);
    var fits=(lower>0||(lower===0&&!bounds[1]))&&(upper<0||(upper===0&&bounds[3]));
    out.textContent='OmniCrawler '+v+(fits?' 满足此条目的宿主版本要求；依赖与验签仍由客户端检查。':
                                         ' 不满足此条目的宿主版本要求，此条目版本不可用。');
  }
  function restore(){
    input.value='';note.textContent='';
    try{
      // One catalog per deployment; nested IDs share that catalog, not another site on the same origin.
      if(location.protocol==='http:'||location.protocol==='https:'){
        key='oc-market:core-version:'+new URL(box.dataset.catalog,location.href).pathname;
        storage=window.sessionStorage;
        var saved=storage.getItem(key);
        if(saved&&release(saved)===saved){
          input.value=saved;note.textContent='已使用本标签页记住的版本。';
        }
      }
    }catch(_e){storage=null;}
    if(!storage){note.textContent=unavailable;}
    refresh();
  }
  remember.addEventListener('click',function(){
    var v=release(input.value);
    if(!storage||!v){return;}
    try{storage.setItem(key,v);note.textContent='已为本标签页记住 '+v+'。';}
    catch(_e){note.textContent=unavailable;}
  });
  document.getElementById('core-clear').addEventListener('click',function(){
    input.value='';refresh();
    try{
      if(storage){storage.removeItem(key);note.textContent='已清除本标签页记住的版本。';}
      else{note.textContent=unavailable;}
    }catch(_e){note.textContent='输入已清空，但无法清除浏览器中的记录。';}
  });
  input.addEventListener('input',function(){if(storage){note.textContent='';}refresh();});
  // A cached document must not revive a version cleared from another detail page.
  window.addEventListener('pageshow',function(e){if(e.persisted){restore();}});
  box.hidden=false;
  restore();
})();
(function(){
  var source=document.getElementById('entry-id'),status=document.getElementById('copy-status');
  if(!source||!status){return;}
  document.querySelectorAll('[data-copy]').forEach(function(btn){
    var attempt=0;
    btn.addEventListener('click',function(){
      var value=btn.getAttribute('data-copy')||'',current=++attempt;
      function manual(){
        if(current!==attempt){return;}
        try{
          var selection=window.getSelection(),range=document.createRange();
          if(selection&&value&&source.textContent===value){
            range.selectNodeContents(source);
            selection.removeAllRanges();
            selection.addRange(range);
            if(selection.toString()===value){
              status.textContent='已选中 ID，请使用系统的复制操作。';
              return;
            }
          }
        }catch(_e){}
        status.textContent='未能自动复制，请手动选中上方的 ID 并复制。';
      }
      try{
        if(navigator.clipboard&&navigator.clipboard.writeText){
          navigator.clipboard.writeText(value).then(function(){
            if(current===attempt){status.textContent='已复制 ID。';}
          },manual);
          return;
        }
      }catch(_e){}
      manual();
    });
  });
})();
"""
