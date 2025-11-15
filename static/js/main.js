const numbersList = document.getElementById('numbersList');
const addNumberBtn = document.getElementById('addNumber');
const themeToggle = document.getElementById('themeToggle');

function addNumberField(value=''){
  const row = document.createElement('div');
  row.className = 'number-row';
  row.style.display = 'flex';
  row.style.gap = '8px';
  row.style.marginBottom = '8px';
  row.innerHTML = `
    <input type="tel" name="phone_numbers[]" placeholder="+1234567890" value="${value}" required />
    <button type="button" class="btn danger remove">Remove</button>
  `;
  row.querySelector('.remove').addEventListener('click', ()=> row.remove());
  numbersList.appendChild(row);
}

if(addNumberBtn){
  addNumberBtn.addEventListener('click', ()=> addNumberField());
  // start with one field
  addNumberField();
}

// theme toggle support stored in localStorage
if(themeToggle){
  themeToggle.addEventListener('click', ()=>{
    const r = document.documentElement;
    if(r.classList.contains('dark')){
      r.classList.remove('dark');
      localStorage.setItem('theme','light');
    }else{
      r.classList.add('dark');
      localStorage.setItem('theme','dark');
    }
  });
}

(function initTheme(){
  const v = localStorage.getItem('theme');
  if(v==='dark') document.documentElement.classList.add('dark');
})();
