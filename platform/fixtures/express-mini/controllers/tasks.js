'use strict';

var db = require('../db');

// Every task route is under a project the signed-in user owns.
function project(req) {
  return db('projects').where({ id: req.params.projectId, owner_id: req.user.id }).first();
}

exports.list = function (req, res, next) {
  project(req)
    .then(function (found) {
      if (!found) {
        return res.status(404).json({ error: 'Project not found' });
      }
      return db('tasks').where({ project_id: found.id }).orderBy(['priority', 'id'])
        .then(function (rows) { res.json(rows); });
    })
    .catch(next);
};

exports.create = function (req, res, next) {
  project(req)
    .then(function (found) {
      if (!found) {
        return res.status(404).json({ error: 'Project not found' });
      }
      var row = {
        project_id: found.id,
        title: req.body.title,
        status: req.body.status || 'todo',
        due_on: req.body.due_on || null,
        priority: req.body.priority || 0
      };
      return db('tasks').returning('id').insert(row).then(function (rows) {
        return db('tasks').where({ id: rows[0].id }).first().then(function (task) {
          res.status(201).json(task);
        });
      });
    })
    .catch(next);
};

exports.update = function (req, res, next) {
  project(req)
    .then(function (found) {
      if (!found) {
        return res.status(404).json({ error: 'Project not found' });
      }
      var task = db('tasks').where({ id: req.params.id, project_id: found.id });
      return task.clone().update({ status: req.body.status, updated_at: db.fn.now() }).then(function (count) {
        if (!count) {
          return res.status(404).json({ error: 'Task not found' });
        }
        return task.first().then(function (row) { res.json(row); });
      });
    })
    .catch(next);
};

exports.remove = function (req, res, next) {
  project(req)
    .then(function (found) {
      if (!found) {
        return res.status(404).json({ error: 'Project not found' });
      }
      return db('tasks').where({ id: req.params.id, project_id: found.id }).del().then(function (count) {
        if (!count) {
          return res.status(404).json({ error: 'Task not found' });
        }
        res.sendStatus(204);
      });
    })
    .catch(next);
};
