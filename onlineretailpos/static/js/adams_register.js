/* All mutations share one FIFO; never navigate/reload while scans are queued. */
(function () {
  'use strict';
  const search = document.getElementById('product-search-input');
  const list = document.getElementById('product-search-list');
  const scan = document.getElementById('id_barcode');
  const scanQty = document.getElementById('id_qty');
  const form = scan && scan.form;
  const table = document.querySelector('table.pos-table');
  if (!search || !list || !table || !form) return;
  const token = form.querySelector('[name=csrfmiddlewaretoken]').value;
  const currency = table.dataset.currency || 'TZS';
  const queue = []; let busy = false, searchSeq = 0, timer, results = [], selected = -1;
  let uncertain = false;
  const notice = document.createElement('div');
  notice.setAttribute('role','status'); notice.setAttribute('aria-live','polite');
  notice.className = 'alert alert-danger py-2 mb-2 d-none';
notice.style.width = '100%';
form.insertBefore(notice, form.firstChild);

function message(text, error) {
    notice.className = error
        ? 'alert alert-danger py-2 mb-2'
        : 'd-none';

    notice.textContent = error ? text : '';

    if (error) {
        try {
            if (typeof playStockAlert === 'function')
                playStockAlert();
        } catch (e) {}
    }
}
  function focusScanner(){if(document.activeElement===document.body||document.activeElement===scan||document.activeElement===search)scan.focus();}
  function setText(id,v){const el=document.getElementById(id);if(el)el.textContent=v;}
  function money(v){return currency+' '+(v??'0.00');}
  function totals(d){setText('transaction-subtotal',d.cart_subtotal_formatted);setText('transaction-tax',d.cart_tax_formatted);setText('transaction-total',d.cart_total_formatted);document.querySelectorAll('#disable_1,#disable_2,#disable_4,#disable_P_1,#disable_P_5,#disable_P_8,#disable_P_debt').forEach(el=>el.disabled=Number(d.cart_total)<=0);}
  function rowFor(code){return Array.from(table.querySelectorAll('tr[data-barcode]')).find(r=>r.dataset.barcode===String(code));}
  function apply(d, requested){
    const code=String(d.barcode||requested); let row=rowFor(code)||rowFor(requested);
    if(d.removed){if(row)row.remove();}
    else {
      if(!row){row=table.insertRow(-1);row.innerHTML='<th style="text-align:left"></th><td style="text-align:center"><input class="pos-qty-input cart-qty-input" type="number" min="1" step="1" readonly title="Click to edit quantity"></td><td style="text-align:center"><button type="button" class="btn btn-danger btn-sm pos-void-btn cart-void-btn">Void</button></td><td class="cart-price"></td><td class="cart-tax"></td><td class="cart-deposit"></td><td class="cart-line-total"></td>';}
      row.dataset.barcode=code;row.querySelectorAll('input,button').forEach(el=>el.dataset.barcode=code);
      const heading=row.cells[0]; heading.textContent=code;heading.appendChild(document.createElement('br'));heading.appendChild(document.createTextNode(d.name||''));
      if(d.low_stock){const badge=document.createElement('div');badge.className=d.stock_left<=0?'text-danger small':'text-warning small';badge.textContent=d.stock_left<=0?'OUT OF STOCK':'LOW STOCK — '+d.stock_left+' left';heading.appendChild(badge);}
      row.querySelector('.cart-qty-input').value=d.new_quantity;
      row.querySelector('.cart-price').textContent=money(d.price_formatted||d.price);
      row.querySelector('.cart-tax').textContent=money(d.line_tax_formatted);
      row.querySelector('.cart-deposit').textContent=money(d.line_deposit_formatted);
      row.querySelector('.cart-line-total').textContent=money(d.line_total_formatted);
    }
    const empty=document.getElementById('empty-cart-row');if(empty)empty.remove();
    if(!table.querySelector('tr[data-barcode]')){const r=table.insertRow(-1);r.id='empty-cart-row';const c=r.insertCell();c.colSpan=7;c.textContent='No items in cart.';c.style.textAlign='center';}
    totals(d);
  }
  function enqueue(url,barcode,quantity){if(uncertain){message('Reload and verify the cart before scanning again.',true);return;}queue.push({url,barcode,quantity});drain();}
  async function drain(){if(busy)return;busy=true;
    while(queue.length){const job=queue.shift();try{
      const r=await fetch(job.url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':token,'Accept':'application/json'},body:JSON.stringify({barcode:job.barcode,quantity:job.quantity})});
      const d=await r.json();
      if(!r.ok||!d.success){message(d.error||'Operation rejected.',true);continue;}
      apply(d,job.barcode); if(!queue.length&&!notice.classList.contains('alert-danger'))message('Scanner ready · '+d.count+' units in cart.',false);
    }catch(e){uncertain=true;message('Connection interrupted. Cart may have changed. '+queue.length+' queued scans were not sent. Reload and verify before continuing.',true);queue.length=0;break;}}
    busy=false;focusScanner();
  }
  function add(code,qty){if(!code.trim())return;if(!Number.isInteger(qty)||qty<1){message('Enter a positive whole quantity.',true);return;}if(!busy)message('Processing scan…',false);enqueue('/cart/add_ajax/',code,qty);}
  form.addEventListener('submit',e=>{e.preventDefault();const code=scan.value;const q=Number(scanQty.value||1);scan.value='';scanQty.value='1';scan.focus();add(code,q);});
  function clearSearch(){searchSeq++;clearTimeout(timer);results=[];selected=-1;list.style.display='none';list.replaceChildren();}
  function choose(code){search.value='';clearSearch();scan.focus();add(String(code),1);}
  search.addEventListener('input',()=>{clearSearch();const q=search.value.trim();if(!q)return;const seq=searchSeq;timer=setTimeout(async()=>{try{const r=await fetch('/ajax/product_search/?q='+encodeURIComponent(q),{credentials:'same-origin'});const d=await r.json();if(seq!==searchSeq||q!==search.value.trim())return;results=d.results||[];results.forEach((p,i)=>{const el=document.createElement('button');el.type='button';el.className='ps-item btn btn-light btn-block text-left';el.dataset.index=i;el.textContent=p.name+' · '+p.barcode+' · stock '+p.qty;el.addEventListener('click',()=>choose(p.barcode));list.appendChild(el);});list.style.display=results.length?'block':'none';}catch(e){if(seq===searchSeq)clearSearch();}},180);});
  search.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();const q=search.value.trim();if(selected>=0&&results[selected])choose(results[selected].barcode);else if(q)choose(q);}else if(e.key==='ArrowDown'||e.key==='ArrowUp'){if(!results.length)return;e.preventDefault();selected=(selected+(e.key==='ArrowDown'?1:results.length-1)+results.length)%results.length;Array.from(list.children).forEach((el,i)=>el.classList.toggle('active',i===selected));}else if(e.key==='Escape')clearSearch();});
  table.querySelectorAll('.cart-qty-input').forEach(el=>{el.readOnly=true;el.title='Click to edit quantity';});
  table.addEventListener('click',e=>{const qty=e.target.closest('.cart-qty-input');const btn=e.target.closest('.cart-void-btn');if(qty){e.preventDefault();const current=qty.value;const value=window.prompt('Enter exact quantity',current);scan.focus();if(value===null)return;const n=Number(value);if(!Number.isInteger(n)||n<1){message('Enter a positive whole quantity.',true);return;}enqueue('/cart/update_quantity/',qty.dataset.barcode,n);}else if(btn){if(confirm('Remove this product from cart?'))enqueue('/cart/void_item_ajax/',btn.dataset.barcode,0);scan.focus();}});
  // Prevent payment, return, suspend, clear and navigation before FIFO settles.
  document.addEventListener('click',e=>{if(!busy&&!queue.length&&!uncertain)return;const target=e.target.closest('a,button,[onclick],input[type=submit]');if(!target||form.contains(target)||table.contains(target)||list.contains(target))return;e.preventDefault();e.stopImmediatePropagation();message(uncertain?'Reload and verify the cart first.':'Scans are still processing. Wait for scanner ready.',true);},true);
  document.addEventListener('submit',e=>{if(e.target!==form&&(busy||queue.length||uncertain)){e.preventDefault();e.stopImmediatePropagation();message('Finish processing scans first.',true);}},true);
  window.addEventListener('beforeunload',e=>{if(busy||queue.length){e.preventDefault();e.returnValue='';}});
  scan.focus();
})();
