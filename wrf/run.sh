set -e
W=/home/wrfuser; cd $W/WPS; cp /work/namelist.wps .
ls /work/WPS_GEOG | head -40
ln -sf ungrib/Variable_Tables/Vtable.GFS Vtable; ./link_grib.csh /work/gfs/gfs.f*
./geogrid.exe > /work/geogrid.log 2>&1 || { tail -30 /work/geogrid.log; exit 1; }; tail -2 /work/geogrid.log
./ungrib.exe > /work/ungrib.log 2>&1 || { tail -30 /work/ungrib.log; exit 1; }; tail -2 /work/ungrib.log
./metgrid.exe > /work/metgrid.log 2>&1 || { tail -30 /work/metgrid.log; exit 1; }; tail -2 /work/metgrid.log
cp geo_em.d0*.nc /work/ ; cd $W/WRF/test/em_real; rm -f namelist.input; cp /work/namelist.input .; ln -sf $W/WPS/met_em.* .
mpirun -np 4 ./real.exe || true; tail -3 rsl.error.0000; grep -q "SUCCESS COMPLETE REAL" rsl.error.0000 || { grep -h -A4 -i "fatal\|error" rsl.error.* | head -30; exit 1; }
date; (while sleep 300; do grep "Timing for main" rsl.error.0000 | grep "domain   2\|domain  2" | tail -1; done) & P=$!
timeout 325m mpirun -np 4 ./wrf.exe || true; kill $P; date; tail -3 rsl.error.0000; grep -h -A4 -i fatal rsl.error.* | head; mv wrfout_d0* /work/
