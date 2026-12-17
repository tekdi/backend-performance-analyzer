import { Entity, PrimaryGeneratedColumn, Column } from 'typeorm';

@Entity('tenant')
export class Tenant {
  @PrimaryGeneratedColumn()
  id: number;

  @Column({ unique: true })
  slug: string;
}
