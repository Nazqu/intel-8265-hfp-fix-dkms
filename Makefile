obj-m += btusb.o
ccflags-y += -I$(src)

KDIR ?= /lib/modules/$(KERNELRELEASE)/build
LLVM_FLAG := $(if $(shell grep -s "^CONFIG_CC_IS_CLANG=y" $(KDIR)/.config),LLVM=1,)

all:
	$(MAKE) $(LLVM_FLAG) -C $(KDIR) M=$(CURDIR) modules

clean:
	$(MAKE) $(LLVM_FLAG) -C $(KDIR) M=$(CURDIR) clean
