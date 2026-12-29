# Runs inside the ncar/iwrf container: GFS -> ungrib -> metgrid -> real -> wrf. Output lands in /work.
for l in libnetcdff.so.7 libnetcdf.so libhdf5.so libjasper.so libpng16.so libifcore.so libmpi.so libmpifort.so libimf.so libiomp5.so; do
  f=$(find / -name "$l*" -not -path "/proc/*" 2>/dev/null | head -1); [ -n "$f" ] && export LD_LIBRARY_PATH="$(dirname $f):$LD_LIBRARY_PATH"; done
[ -f /opt/intel/oneapi/setvars.sh ] && . /opt/intel/oneapi/setvars.sh >/dev/null 2>&1; export I_MPI_FABRICS=shm
export LD_LIBRARY_PATH=/work/png12/lib:$LD_LIBRARY_PATH
for x in WPS/ungrib.exe WPS/metgrid.exe WRF/main/real.exe WRF/main/wrf.exe; do ldd /home/wrfuser/$x | grep "not found" && echo "missing in $x"; done; which mpirun
set -e
W=/home/wrfuser; cd $W/WPS; cp /work/namelist.wps .
ln -sf ungrib/Variable_Tables/Vtable.GFS Vtable; ./link_grib.csh /work/gfs/gfs.f*
cp /work/static/geo_em.d0*.nc .   # the map never changes, so it was built once (run-static branch)
./ungrib.exe > /work/ungrib.log 2>&1 || { tail -30 /work/ungrib.log; exit 1; }; tail -2 /work/ungrib.log
./metgrid.exe > /work/metgrid.log 2>&1 || { tail -30 /work/metgrid.log; exit 1; }; tail -2 /work/metgrid.log
cd $W/WRF/test/em_real; rm -f namelist.input; cp /work/namelist.input .; ln -sf $W/WPS/met_em.* .
mpirun -np 4 ./real.exe || true; tail -3 rsl.error.0000; grep -q "SUCCESS COMPLETE REAL" rsl.error.0000 || { grep -h -A4 -i "fatal\|error" rsl.error.* | head -30; exit 1; }
date; (while sleep 300; do grep "Timing for main" rsl.error.0000 | grep "domain   2\|domain  2" | tail -1; done) & P=$!
timeout 325m mpirun -np 4 ./wrf.exe || true; kill $P; date; tail -3 rsl.error.0000; grep -h -A4 -i fatal rsl.error.* | head; mv wrfout_d0* /work/
