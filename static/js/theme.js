document.getElementById('themeToggle')?.addEventListener('click', ()=>{
  const r = document.documentElement;
  if(r.classList.contains('dark')){
    r.classList.remove('dark');
    localStorage.setItem('theme','light');
  }else{
    r.classList.add('dark');
    localStorage.setItem('theme','dark');
  }
});
(function(){
  const v = localStorage.getItem('theme');
  if(v==='dark') document.documentElement.classList.add('dark');
})();
