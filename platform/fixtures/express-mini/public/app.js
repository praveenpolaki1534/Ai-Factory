// Lists the signed-in user's projects with the token from the login page.
var token = localStorage.getItem('token');
if (token) {
  fetch('/api/projects', { headers: { Authorization: 'Bearer ' + token } })
    .then(function (res) { return res.ok ? res.json() : []; })
    .then(function (projects) {
      var list = document.getElementById('projects');
      projects.forEach(function (project) {
        var item = document.createElement('li');
        item.textContent = project.name;
        list.appendChild(item);
      });
    });
}
