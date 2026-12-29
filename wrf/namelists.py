"""Settings for the Philly Run: 9 km outer grid, 3 km inner grid centered near Philadelphia.
usage: namelists.py YYYYMMDDHH HOURS DIR"""
import sys
from datetime import datetime, timedelta
from pathlib import Path
a = datetime.strptime(sys.argv[1], "%Y%m%d%H"); H = int(sys.argv[2]); b = a + timedelta(hours=H); D = Path(sys.argv[3])
f = "%Y-%m-%d_%H:%M:%S"
(D / "namelist.wps").write_text(f"""&share
 wrf_core='ARW', max_dom=2, start_date='{a:{f}}','{a:{f}}', end_date='{b:{f}}','{a:{f}}', interval_seconds=10800, io_form_geogrid=2,
/
&geogrid
 parent_id=1,1, parent_grid_ratio=1,3, i_parent_start=1,26, j_parent_start=1,26, e_we=100,148, e_sn=100,148,
 geog_data_res='default','default', dx=9000, dy=9000, map_proj='lambert', ref_lat=40.0, ref_lon=-75.3, truelat1=33.0, truelat2=45.0, stand_lon=-75.3,
 geog_data_path='/work/WPS_GEOG',
/
&ungrib
 out_format='WPS', prefix='FILE',
/
&metgrid
 fg_name='FILE', io_form_metgrid=2,
/
""")
def d(t, w): return "\n".join(f" {w}_{k}={v},{v}," for k, v in (("year", t.year), ("month", t.month), ("day", t.day), ("hour", t.hour)))
(D / "namelist.input").write_text(f"""&time_control
 run_hours={H},
{d(a, 'start')}
{d(b, 'end')}
 interval_seconds=10800, input_from_file=.true.,.true., history_interval=180,60, frames_per_outfile=1000,1000, restart=.false.,
 io_form_history=2, io_form_restart=2, io_form_input=2, io_form_boundary=2,
/
&domains
 time_step=45, max_dom=2, e_we=100,148, e_sn=100,148, e_vert=41,41, p_top_requested=5000, num_metgrid_levels=34, num_metgrid_soil_levels=4,
 sfcp_to_sfcp=.true., dx=9000,3000, dy=9000,3000, grid_id=1,2, parent_id=0,1, i_parent_start=1,26, j_parent_start=1,26, parent_grid_ratio=1,3, parent_time_step_ratio=1,3, feedback=0, smooth_option=0,
/
&physics
 mp_physics=8,8, cu_physics=6,0, ra_lw_physics=4,4, ra_sw_physics=4,4, radt=15,15, bl_pbl_physics=1,1, sf_sfclay_physics=1,1, sf_surface_physics=2,2, bldt=0,0, cudt=0,0,
 num_land_cat=21, num_soil_layers=4, do_radar_ref=1, sf_urban_physics=0,0,
/
&fdda
/
&dynamics
 hybrid_opt=2, w_damping=1, diff_opt=2,2, km_opt=4,4, damp_opt=3, zdamp=5000.,5000., dampcoef=0.2,0.2, non_hydrostatic=.true.,.true., moist_adv_opt=1,1, scalar_adv_opt=1,1, gwd_opt=0,0,
/
&bdy_control
 spec_bdy_width=5, specified=.true.,
/
&grib2
/
&namelist_quilt
 nio_tasks_per_group=0, nio_groups=1,
/
""")
