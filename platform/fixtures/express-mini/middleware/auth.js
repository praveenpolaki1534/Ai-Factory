'use strict';

var jwt = require('jsonwebtoken');
var config = require('../config');

// A bearer token from POST /api/auth/login: { sub: <user id>, role: 'member' | 'admin' }.
function requireAuth(req, res, next) {
  var header = req.headers.authorization || '';
  var token = header.indexOf('Bearer ') === 0 ? header.slice(7) : null;
  if (!token) {
    return res.status(401).json({ error: 'Unauthorized' });
  }
  jwt.verify(token, config.jwtSecret, function (err, payload) {
    if (err) {
      return res.status(401).json({ error: 'Unauthorized' });
    }
    req.user = { id: payload.sub, role: payload.role };
    next();
  });
}

function requireRole(role) {
  return function (req, res, next) {
    if (!req.user || req.user.role !== role) {
      return res.status(403).json({ error: 'Forbidden' });
    }
    next();
  };
}

module.exports = {
  requireAuth: requireAuth,
  requireRole: requireRole
};
