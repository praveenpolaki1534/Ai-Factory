// The form posts JSON to the API and keeps the token for the other pages.
document.getElementById('login').addEventListener('submit', function (event) {
  event.preventDefault();
  var form = event.target;
  fetch(form.action, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: form.email.value, password: form.password.value })
  }).then(function (res) {
    return res.json().then(function (data) {
      if (!res.ok) {
        var error = document.getElementById('error');
        error.textContent = data.error || 'Could not log in';
        error.hidden = false;
        return;
      }
      localStorage.setItem('token', data.token);
      window.location = '/';
    });
  });
});
