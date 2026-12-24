
/* repro: "Apply" and "Export" load the next page natively; go through chain.html (N quick replacements) before it */
document.addEventListener('submit', function (e) {
    var f = e.target;
    if (! f.matches('form.config-form, form[name=dump]')) { return; }
    e.preventDefault(); e.stopImmediatePropagation();
    var fields = Array.from(new FormData(f, e.submitter));
    sessionStorage.setItem('chain', JSON.stringify({ n: 20, action: f.action, fields: fields }));
    location.href = 'setup/index.php';
}, true);
