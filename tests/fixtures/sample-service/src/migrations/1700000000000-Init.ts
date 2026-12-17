import { MigrationInterface, QueryRunner } from 'typeorm';

export class Init1700000000000 implements MigrationInterface {
  public async up(q: QueryRunner): Promise<void> {
    await q.query(`CREATE TABLE "course" ("id" SERIAL NOT NULL, "tenant_id" integer NOT NULL, "status" varchar NOT NULL, CONSTRAINT "PK_course" PRIMARY KEY ("id"))`);
    await q.query(`CREATE TABLE "course_track" ("id" SERIAL NOT NULL, "tenant_id" integer NOT NULL, "user_id" integer NOT NULL, "course_id" integer, "created_at" TIMESTAMP NOT NULL DEFAULT now(), CONSTRAINT "PK_course_track" PRIMARY KEY ("id"))`);
    await q.query(`ALTER TABLE "course_track" ADD CONSTRAINT "FK_track_course" FOREIGN KEY ("course_id") REFERENCES "course"("id") ON DELETE CASCADE`);
    await q.query(`CREATE INDEX "IDX_track_tenant" ON "course_track" ("tenant_id")`);
    await q.query(`CREATE INDEX "IDX_track_tenant_user" ON "course_track" ("tenant_id", "user_id")`);
    await q.query(`CREATE INDEX "IDX_course_live" ON "course" ("tenant_id") WHERE status = 'live'`);
  }
  public async down(): Promise<void> {}
}
