package sensors

import (
	"errors"
	"fmt"
	"os"
	"runtime"
	"syscall"
	"unsafe"

	"golang.org/x/sys/unix"
)

const (
	i2cSlaveIoctl = 0x0703 // I2C_SLAVE: fails with EBUSY if a driver owns the address
	i2cRdwrIoctl  = 0x0707 // I2C_RDWR
	i2cMsgRead    = 0x0001 // I2C_M_RD
)

type i2cMsg struct {
	addr  uint16
	flags uint16
	len   uint16
	buf   uintptr
}

type i2cRdwrData struct {
	msgs  uintptr
	nmsgs uint32
}

// errI2CBusy means a kernel driver owns the address; the caller must not
// touch it.
var errI2CBusy = errors.New("address owned by a kernel driver")

// readI2CReg does one combined write-register/read-byte transaction at
// bus/addr. It claims the address with I2C_SLAVE first, which the kernel
// refuses (EBUSY) for any address a driver has bound, so a working sensor can
// never be touched. Only the single register read goes on the wire.
func readI2CReg(bus int, addr uint16, reg byte) (byte, error) {
	f, err := os.OpenFile(fmt.Sprintf("/dev/i2c-%d", bus), os.O_RDWR, 0)
	if err != nil {
		return 0, fmt.Errorf("open i2c-%d: %w", bus, err)
	}
	defer f.Close()
	fd := f.Fd()
	if _, _, e := unix.Syscall(unix.SYS_IOCTL, fd, i2cSlaveIoctl, uintptr(addr)); e != 0 {
		if e == unix.EBUSY {
			return 0, errI2CBusy
		}
		return 0, fmt.Errorf("i2c slave 0x%02x: %w", addr, e)
	}
	wbuf := []byte{reg}
	rbuf := []byte{0}
	msgs := []i2cMsg{
		{addr: addr, flags: 0, len: 1, buf: uintptr(unsafe.Pointer(&wbuf[0]))},
		{addr: addr, flags: i2cMsgRead, len: 1, buf: uintptr(unsafe.Pointer(&rbuf[0]))},
	}
	data := i2cRdwrData{msgs: uintptr(unsafe.Pointer(&msgs[0])), nmsgs: uint32(len(msgs))}
	_, _, e := unix.Syscall(unix.SYS_IOCTL, fd, i2cRdwrIoctl, uintptr(unsafe.Pointer(&data)))
	runtime.KeepAlive(wbuf)
	runtime.KeepAlive(rbuf)
	runtime.KeepAlive(msgs)
	if e != 0 {
		return 0, e
	}
	return rbuf[0], nil
}

// noAnswer reports whether err is the bus saying "nobody home" (NACK,
// timeout, arbitration) rather than something worth a log line.
func noAnswer(err error) bool {
	var e syscall.Errno
	if errors.As(err, &e) {
		switch e {
		case unix.ENXIO, unix.EREMOTEIO, unix.ETIMEDOUT, unix.EIO, unix.EAGAIN, unix.ENODEV:
			return true
		}
	}
	return false
}

// probeChip reads s's chip-ID register. A NACK is (false, nil): the common,
// silent case. A busy address or an unexpected ID is returned as err so the
// state machine can log it once.
func probeChip(s hpSensor) (bool, error) {
	v, err := readI2CReg(s.Bus, s.Addr, s.Spec.IDReg)
	if err != nil {
		if noAnswer(err) {
			return false, nil
		}
		return false, err
	}
	if v != s.Spec.IDVal {
		return false, fmt.Errorf("0x%02x answered with id 0x%02x, want 0x%02x", s.Addr, v, s.Spec.IDVal)
	}
	return true, nil
}
