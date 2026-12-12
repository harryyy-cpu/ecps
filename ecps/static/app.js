// Show / Hide password
function togglePw(btn) {
    var input = btn.parentElement.querySelector('input');
    var show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    btn.textContent = show ? 'Hide' : 'Show';
    btn.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
}

// Slider <-> number input sync (prediction page)
document.querySelectorAll('input[type=range][data-target]').forEach(function (slider) {
    var input = document.getElementById(slider.dataset.target);
    var tag = document.getElementById(slider.dataset.tag);
    function refresh() { tag.textContent = input.value + slider.dataset.suffix; }
    slider.addEventListener('input', function () { input.value = slider.value; refresh(); });
    input.addEventListener('input', function () { slider.value = input.value; refresh(); });
});

// Location -> auto-fill rate and typical temperature
var loc = document.getElementById('location');
if (loc) {
    var rate = document.getElementById('rate-input');
    var rateTag = document.getElementById('rate-val');
    function showRate() { rateTag.textContent = '₱' + (parseFloat(rate.value) || 0).toFixed(2); }
    rate.addEventListener('input', showRate);
    loc.addEventListener('change', function () {
        var opt = loc.options[loc.selectedIndex];
        rate.value = opt.dataset.rate;
        showRate();
        var temp = document.getElementById('temp-input');
        temp.value = opt.dataset.temp;
        temp.dispatchEvent(new Event('input'));
    });
}
