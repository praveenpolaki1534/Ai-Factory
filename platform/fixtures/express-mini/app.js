'use strict';

var express = require('express');
var path = require('path');
var bodyParser = require('body-parser');

var auth = require('./middleware/auth');
var authRoutes = require('./routes/auth');
var projectRoutes = require('./routes/projects');
var taskRoutes = require('./routes/tasks');
var adminRoutes = require('./routes/admin');
var pages = require('./routes/pages');

var app = express();

app.set('view engine', 'ejs');
app.set('views', path.join(__dirname, 'views'));

app.use(bodyParser.json());
app.use(bodyParser.urlencoded({ extended: false }));
app.use(express.static(path.join(__dirname, 'public')));

app.get('/health', function (req, res) {
  res.json({ status: 'ok' });
});

app.use('/', pages);
app.use('/api/auth', authRoutes);
app.use('/api/projects', auth.requireAuth, projectRoutes);
app.use('/api/projects/:projectId/tasks', auth.requireAuth, taskRoutes);
app.use('/api/admin', auth.requireAuth, auth.requireRole('admin'), adminRoutes);

// Anything a handler passes to next(err) ends here.
app.use(function (err, req, res, next) {
  console.error(err);
  res.status(500).json({ error: 'Internal error' });
});

module.exports = app;
