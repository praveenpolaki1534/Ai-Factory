'use strict';

var knex = require('knex');
var settings = require('./knexfile');

module.exports = knex(settings[process.env.NODE_ENV || 'development']);
