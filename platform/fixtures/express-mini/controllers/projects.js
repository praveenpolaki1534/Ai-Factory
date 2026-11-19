'use strict';

var db = require('../db');

function owned(req) {
  return db('projects').where({ id: req.params.id, owner_id: req.user.id });
}

exports.list = function (req, res, next) {
  db('projects').where({ owner_id: req.user.id }).orderBy('id')
    .then(function (rows) { res.json(rows); })
    .catch(next);
};

exports.show = function (req, res, next) {
  owned(req).first()
    .then(function (project) {
      if (!project) {
        return res.status(404).json({ error: 'Project not found' });
      }
      res.json(project);
    })
    .catch(next);
};

exports.create = function (req, res, next) {
  var row = { name: req.body.name, budget: req.body.budget || null, owner_id: req.user.id };
  db('projects').returning('id').insert(row)
    .then(function (rows) {
      return db('projects').where({ id: rows[0].id }).first();
    })
    .then(function (project) { res.status(201).json(project); })
    .catch(next);
};

exports.update = function (req, res, next) {
  owned(req).update({ name: req.body.name, budget: req.body.budget || null, updated_at: db.fn.now() })
    .then(function (count) {
      if (!count) {
        return res.status(404).json({ error: 'Project not found' });
      }
      return owned(req).first().then(function (project) { res.json(project); });
    })
    .catch(next);
};

exports.remove = function (req, res, next) {
  owned(req).del()
    .then(function (count) {
      if (!count) {
        return res.status(404).json({ error: 'Project not found' });
      }
      res.sendStatus(204);
    })
    .catch(next);
};
