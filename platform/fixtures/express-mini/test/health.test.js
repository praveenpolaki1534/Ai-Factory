'use strict';

var test = require('node:test');
var assert = require('node:assert');
var http = require('node:http');

process.env.NODE_ENV = 'test';
var app = require('../app');

function get(server, path) {
  return new Promise(function (resolve, reject) {
    http.get({ port: server.address().port, path: path }, function (res) {
      var body = '';
      res.on('data', function (chunk) { body += chunk; });
      res.on('end', function () { resolve({ status: res.statusCode, body: body }); });
    }).on('error', reject);
  });
}

test('the health check answers ok', async function () {
  var server = app.listen(0);
  try {
    var res = await get(server, '/health');
    assert.strictEqual(res.status, 200);
    assert.deepStrictEqual(JSON.parse(res.body), { status: 'ok' });
  } finally {
    server.close();
  }
});

test('the projects need a token', async function () {
  var server = app.listen(0);
  try {
    var res = await get(server, '/api/projects');
    assert.strictEqual(res.status, 401);
    assert.deepStrictEqual(JSON.parse(res.body), { error: 'Unauthorized' });
  } finally {
    server.close();
  }
});
