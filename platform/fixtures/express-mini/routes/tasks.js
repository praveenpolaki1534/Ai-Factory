'use strict';

var express = require('express');
var body = require('express-validator').body;
var validate = require('../middleware/validate');
var tasks = require('../controllers/tasks');

// Mounted under /api/projects/:projectId/tasks, so it needs the parent's parameters.
var router = express.Router({ mergeParams: true });

var STATUSES = ['todo', 'doing', 'done'];

router.get('/', tasks.list);
router.post('/', [
  body('title').isString().isLength({ min: 1, max: 200 }),
  body('status').optional().isIn(STATUSES),
  body('due_on').optional({ nullable: true }).isISO8601(),
  body('priority').optional().isInt({ min: 0, max: 5 })
], validate, tasks.create);
router.patch('/:id', [body('status').isIn(STATUSES)], validate, tasks.update);
router.delete('/:id', tasks.remove);

module.exports = router;
