import { Entity, PrimaryGeneratedColumn, Column, ManyToOne, OneToMany, JoinColumn, Index } from 'typeorm';
import { Tenant } from '../tenant.entity';
import { CourseTrack } from './course-track.entity';

@Entity('course')
@Index(['tenantId', 'status'])
export class Course {
  @PrimaryGeneratedColumn()
  id: number;

  @Column({ name: 'tenant_id' })
  tenantId: number;

  @Column()
  status: string;

  @ManyToOne(() => Tenant, { eager: true })
  @JoinColumn({ name: 'tenant_id' })
  tenant: Tenant;

  @OneToMany(() => CourseTrack, (t) => t.course)
  tracks: Promise<CourseTrack[]>;
}
