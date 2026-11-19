'use strict';

var bcrypt = require('bcryptjs');
var jwt = require('jsonwebtoken');
var db = require('../db');
var config = require('../config');

exports.register = function (req, res, next) {
  var email = req.body.email;
  db('users').where({ email: email }).first()
    .then(function (existing) {
      if (existing) {
        return res.status(409).json({ error: 'Email already registered' });
      }
      return bcrypt.hash(req.body.password, 10).then(function (hash) {
        return db('users').returning('id').insert({ email: email, name: req.body.name, password_hash: hash, role: 'member' })
          .then(function (rows) {
            res.status(201).json({ id: rows[0].id, email: email, name: req.body.name, role: 'member' });
          });
      });
    })
    .catch(next);
};

exports.login = function (req, res, next) {
  db('users').where({ email: req.body.email }).first()
    .then(function (user) {
      if (!user) {
        return res.status(401).json({ error: 'Invalid credentials' });
      }
      return bcrypt.compare(req.body.password, user.password_hash).then(function (ok) {
        if (!ok) {
          return res.status(401).json({ error: 'Invalid credentials' });
        }
        var token = jwt.sign({ sub: user.id, role: user.role }, config.jwtSecret, { expiresIn: config.tokenLifetime });
        res.json({ token: token });
      });
    })
    .catch(next);
};

exports.me = function (req, res, next) {
  db('users').select('id', 'email', 'name', 'role').where({ id: req.user.id }).first()
    .then(function (user) {
      if (!user) {
        return res.status(404).json({ error: 'User not found' });
      }
      res.json(user);
    })
    .catch(next);
};
