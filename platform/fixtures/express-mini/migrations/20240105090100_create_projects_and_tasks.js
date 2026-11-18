'use strict';

exports.up = function (knex) {
  return knex.schema
    .createTable('projects', function (table) {
      table.increments('id');
      table.string('name', 120).notNullable();
      table.decimal('budget', 10, 2);
      table.integer('owner_id').unsigned().notNullable()
        .references('id').inTable('users').onDelete('CASCADE');
      table.timestamps(true, true);
      table.unique(['owner_id', 'name']);
    })
    .createTable('tasks', function (table) {
      table.increments('id');
      table.integer('project_id').unsigned().notNullable()
        .references('projects.id').onDelete('CASCADE');
      table.string('title', 200).notNullable();
      table.enu('status', ['todo', 'doing', 'done']).notNullable().defaultTo('todo');
      table.date('due_on');
      table.json('meta');
      table.timestamps(true, true);
      table.index(['project_id', 'status']);
    });
};

exports.down = function (knex) {
  return knex.schema.dropTable('tasks').dropTable('projects');
};
