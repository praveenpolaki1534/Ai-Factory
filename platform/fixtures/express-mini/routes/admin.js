'use strict';

var express = require('express');
var db = require('../db');

var router = express.Router();

router.get('/users', function (req, res, next) {
  db('users').select('id', 'email', 'name', 'role').orderBy('id')
    .then(function (rows) { res.json(rows); })
    .catch(next);
});

router.delete('/users/:id', function (req, res, next) {
  db('users').where({ id: req.params.id }).del()
    .then(function (count) {
      if (!count) {
        return res.status(404).json({ error: 'User not found' });
      }
      res.sendStatus(204);
    })
    .catch(next);
});

module.exports = router;
