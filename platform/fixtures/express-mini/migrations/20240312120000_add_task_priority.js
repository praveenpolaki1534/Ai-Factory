'use strict';

// Added later: tasks are ordered by priority, and the unused meta column is gone.
exports.up = function (knex) {
  return knex.schema.alterTable('tasks', function (table) {
    table.integer('priority').notNullable().defaultTo(0);
    table.dropColumn('meta');
  });
};

exports.down = function (knex) {
  return knex.schema.alterTable('tasks', function (table) {
    table.dropColumn('priority');
    table.json('meta');
  });
};
