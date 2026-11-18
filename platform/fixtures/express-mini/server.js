'use strict';

var app = require('./app');
var config = require('./config');

// Scheduled work runs in the web process, as many older Express apps do.
require('./jobs/cleanup');

app.listen(config.port, function () {
  console.log('express-mini listening on ' + config.port);
});
