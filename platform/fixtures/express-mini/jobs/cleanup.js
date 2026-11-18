'use strict';

var cron = require('node-cron');
var db = require('../db');

// Every night at 03:00: tasks done for more than 30 days are removed.
cron.schedule('0 3 * * *', function purgeDoneTasks() {
  var cutoff = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString();
  db('tasks').where('status', 'done').where('updated_at', '<', cutoff).del()
    .then(function (count) { console.log('purged ' + count + ' done tasks'); })
    .catch(function (err) { console.error(err); });
});
