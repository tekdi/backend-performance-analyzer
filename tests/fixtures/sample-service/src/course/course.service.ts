import { Injectable } from '@nestjs/common';
import { InjectRepository } from '@nestjs/typeorm';
import { In, Repository } from 'typeorm';
import { Course } from './course.entity';
import { CourseTrack } from './course-track.entity';

const STATUSES = ['draft', 'live'];

@Injectable()
export class CourseService {
  constructor(
    @InjectRepository(Course) private readonly courseRepository: Repository<Course>,
    @InjectRepository(CourseTrack) private readonly trackRepository: Repository<CourseTrack>,
    private readonly progressService: ProgressService,
  ) {}

  // CASE: repository query inside loop -> query-in-loop
  async getUserCourses(userId: number) {
    const courses = await this.courseRepository.find({ where: { status: 'live' } });
    const result = [];
    for (const course of courses) {
      const track = await this.trackRepository.findOne({ where: { course: { id: course.id }, userId } });
      result.push({ ...course, track });
    }
    return result;
  }

  // CASE: N parallel queries via Promise.all(map)
  async getProgress(ids: number[]) {
    return Promise.all(ids.map((id) => this.trackRepository.findOneBy({ id })));
  }

  // CASE: batched correctly -> must NOT be flagged as query-in-loop
  async getProgressBatched(ids: number[]) {
    const rows = await this.trackRepository.find({ where: { id: In(ids) }, take: 500 });
    const byId = new Map(rows.map((r) => [r.id, r]));
    return ids.map((id) => byId.get(id));
  }

  // CASE: array .find / .map without queries -> must NOT be flagged
  pickFirstLive(courses: Course[]) {
    const names = courses.map((c) => c.status.toUpperCase());
    return courses.find((c) => c.status === 'live') && names;
  }

  // CASE: sequential independent operations
  async dashboard(tenantId: number) {
    const courseCount = await this.courseRepository.count({ where: { tenantId } });
    const trackCount = await this.trackRepository.count({ where: { tenantId } });
    return { courseCount, trackCount };
  }

  // CASE: service call inside loop
  async enrichAll(userIds: number[]) {
    for (const u of userIds) {
      await this.progressService.recompute(u);
    }
  }

  // CASE: query builder without take
  async recent(tenantId: number, userId: number) {
    return this.trackRepository
      .createQueryBuilder('t')
      .where('t.tenant_id = :tenantId AND t.user_id = :userId', { tenantId, userId })
      .orderBy('t.created_at', 'DESC')
      .getMany();
  }

  // CASE: bounded query builder -> NOT unbounded
  async recentPage(tenantId: number) {
    return this.trackRepository.createQueryBuilder('t').where('t.tenant_id = :tenantId', { tenantId }).take(20).getMany();
  }

  // CASE: write in loop
  async importTracks(rows: CourseTrack[]) {
    for (const row of rows) {
      await this.trackRepository.save(row);
    }
  }

  // CASE: fixed small loop (scanner flags; false-positive guard must downgrade during review)
  async countByStatus() {
    const out = {};
    for (const s of STATUSES) {
      out[s] = await this.courseRepository.count({ where: { status: s } });
    }
    return out;
  }
}

class ProgressService {
  async recompute(_u: number) {}
}
